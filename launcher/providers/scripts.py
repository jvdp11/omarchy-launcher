"""Script commands: any executable in ~/.config/omarchy/launcher/commands/.

A script describes itself in comments near the top:

  # @launcher.schemaVersion 1
  # @launcher.title Public IP
  # @launcher.mode fullOutput        silent | compact | fullOutput | inline | list
  # @launcher.icon 🌐
  # @launcher.argument1 { "type": "text", "placeholder": "Query", "optional": true }
  # @launcher.needsConfirmation true

(Headers written as @raycast.* are read the same way, so existing
script-command collections work unchanged.)

A list script is a search source: with `@launcher.prefix man` it gets the
query as $1 and prints one JSON object per line, {"title", "subtitle", "icon",
"accessory", "action"}, where action is {"open": url}, {"copy": text},
{"paste": text} or {"run": [argv]}.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import subprocess
import threading
import time
import urllib.parse

from . import Provider, action, close, detail, form, item, paste_after_close, toast
from .. import util

HEADER = re.compile(r"^\s*(?:#|//|--|;)\s*@(?:raycast|launcher)\.(\w+)\s+(.*?)\s*$")
MAX_OUTPUT = 200_000
CONFIRM_FOR = 300


def parse_header(path: str) -> dict | None:
    """The @launcher. fields of a script, or None if it has none."""
    meta = {}
    arguments = {}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None
            for _ in range(61):
                line = f.readline(8193)
                if not line:
                    break
                if len(line) > 8192:
                    return None
                m = HEADER.match(line)
                if not m:
                    continue
                key, value = m.groups()
                am = re.fullmatch(r"argument(\d)", key)
                if am:
                    try:
                        arg = json.loads(value)
                    except ValueError:
                        continue
                    if isinstance(arg, dict):
                        arguments[int(am.group(1))] = arg
                else:
                    meta[key] = value
    except OSError:
        return None
    if not meta.get("title"):
        return None
    meta["arguments"] = [arg for _, arg in sorted(arguments.items())][:3]
    meta["identity"] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    return meta


def needs_confirmation(meta: dict) -> bool:
    """@launcher.needsConfirmation (or Raycast's spelling): true, yes or 1, in any case."""
    return str(meta.get("needsConfirmation", "")).strip().lower() in ("true", "yes", "1")


def script_dirs() -> list[str]:
    dirs = [str(util.USER_DIR / "commands"), str(util.PLUGIN_DIR / "commands")]
    return [d for d in dirs if os.path.isdir(d)]


class Scripts(Provider):
    id = "scripts"
    name = "Script commands"
    description = "Your scripts in ~/.config/omarchy/launcher/commands"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []
        self.lists: list[dict] = []
        self.pending_args: dict[str, tuple] = {}
        self.pending_confirmations: dict[str, tuple] = {}
        self.confirmed_lists: dict[str, tuple] = {}
        self._confirm_lock = threading.Lock()

    def leave_query(self):
        with self._confirm_lock:
            self.pending_args.clear()
            self.pending_confirmations.clear()

    @staticmethod
    def _current(it):
        path = it["_path"]
        meta = parse_header(path) if os.access(path, os.X_OK) else None
        if meta is None:
            return None
        return dict(it, title=meta["title"], _confirm=needs_confirmation(meta), _args=meta["arguments"],
                    _mode=meta.get("mode", "silent"), _prefix=meta.get("prefix", it.get("_prefix", "")),
                    _identity=meta["identity"])

    def _list_allowed(self, it):
        with self._confirm_lock:
            identity, expires = self.confirmed_lists.get(it["_path"], (None, 0))
        return not it["_confirm"] or (it["_identity"] == identity and expires > time.monotonic())

    def refresh(self):
        items, lists = [], []
        for d in script_dirs():
            for name in sorted(os.listdir(d)):
                path = os.path.join(d, name)
                if not os.path.isfile(path) or not os.access(path, os.X_OK):
                    continue
                meta = parse_header(path)
                if not meta:
                    continue
                icon = meta.get("icon", "")
                if icon.startswith(("http://", "https://")) or "/" in icon or "." in icon:
                    icon = ""   # no remote or file icons; a glyph or emoji only
                mode = meta.get("mode", "silent")
                it = item("scripts", path, meta["title"], subtitle=meta.get("description") or meta.get("packageName") or "Script",
                          icon=icon or "󰆍", accessory=meta.get("packageName") or "Script",
                          _keywords=[meta.get("packageName", ""), name], _path=path, _mode=mode,
                          _args=meta["arguments"], _confirm=needs_confirmation(meta),
                          _prefix=meta.get("prefix", ""), _dir=d, _identity=meta["identity"])
                if meta["arguments"]:
                    it["arg"] = {"placeholder": meta["arguments"][0].get("placeholder") or "Argument"}
                (lists if mode == "list" else items).append(it)
        self.items = items
        self.lists = lists

    def search(self, q, scoped):
        return self.rank(q, self.items + [dict(l, arg=None) for l in self.lists])

    def browse(self):
        return self.items + self.lists

    def resolve(self, item_id):
        for it in self.items + self.lists:
            if it["id"] == item_id:
                return it
        return None

    # List scripts act as sources of their own, behind their prefix.
    def list_prefixes(self) -> dict[str, dict]:
        return {l["_prefix"]: l for l in self.lists if l["_prefix"]}

    def list_search(self, script: dict, q: str) -> list[dict]:
        current = self._current(script)
        if current is None or current["_mode"] != "list" or script.get("_identity", current["_identity"]) != current["_identity"]:
            return []
        script = current
        if not self._list_allowed(script):
            return [dict(script, arg=None, score=1000,
                         subtitle="Confirm this script before searching it")]
        try:
            code, stdout, _ = util.communicate([script["_path"], q], timeout=5, cwd=script["_dir"], max_output=MAX_OUTPUT)
        except (OSError, subprocess.SubprocessError):
            return []
        if code != 0:
            return []
        items = []
        for n, line in enumerate(stdout[:MAX_OUTPUT].splitlines()[:200]):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not row.get("title"):
                continue
            act = row.get("action") if isinstance(row.get("action"), dict) else {}
            items.append(item("scripts", f"{script['_path']}#{n}", str(row["title"])[:300],
                              subtitle=str(row.get("subtitle") or "")[:300], icon=str(row.get("icon") or script["icon"])[:8],
                              accessory=str(row.get("accessory") or "")[:40], recordable=False, score=500 - n,
                              _row_action=act, _path=script["_path"], _dir=script["_dir"], _identity=script["_identity"]))
        return items

    def actions(self, it):
        if "_row_action" in it:
            return [action("default", "Open", "󰏌"), action("copy", "Copy title", "󰆏", "ctrl+c")]
        if it.get("_mode") == "list":
            return [action("default", "Search", "󰍉")]
        return [action("default", "Run", "󰘳"), action("edit", "Edit script", "󰏫", "ctrl+e"),
                action("folder", "Open commands folder", "󰉋", "ctrl+o")]

    def run(self, it, aid, arg):
        if "_row_action" in it:
            current = self._current(it)
            if current is None or current["_mode"] != "list" or current["_identity"] != it["_identity"] or not self._list_allowed(current):
                return [toast("That script changed; search again", True)]
            return self._row(it, aid)
        if aid == "edit":
            util.editor(it["_path"])
            return [close()]
        if aid == "folder":
            util.open_target(it["_dir"])
            return [close()]
        # Read the script's header again now: it may have changed (or gained a
        # confirmation) since the list was built.
        if aid != "default":
            return []
        current = self._current(it)
        if current is None:
            return [toast(f"{it['title']} is gone or no longer a launcher script", True)]
        if it.get("_identity", current["_identity"]) != current["_identity"]:
            return [toast("That script changed; refresh the launcher", True)]
        it = current
        if it.get("_mode") == "list":
            if it.get("_confirm"):
                return self._confirmation(it, [])
            return self._execute(it, [])
        # Collect the arguments one prompt at a time.
        key = (it["id"], it.get("_selection"))
        with self._confirm_lock:
            identity, args = self.pending_args.pop(key, (it["_identity"], []))
        if identity != it["_identity"]:
            return [toast("The script changed; select it again", True)]
        if len(args) > len(it["_args"]) or (arg is not None and
                                           (not isinstance(arg, str) or "\x00" in arg or len(arg) > 4096)):
            return [toast("Invalid script arguments; select the script again", True)]
        if it["_args"]:
            if arg is not None:
                args = args + [arg]
            spec = it["_args"]
            while len(args) < len(spec) and spec[len(args)].get("optional") and arg is None:
                args.append("")
            if len(args) < len(spec):
                with self._confirm_lock:
                    self.pending_args[key] = (it["_identity"], args)
                nxt = spec[len(args)]
                return [{"type": "arg", "item": it["id"], "action": aid, "title": it["title"],
                         "placeholder": nxt.get("placeholder") or f"Argument {len(args) + 1}"}]
            if len(args) != len(spec):
                return [toast("The script's arguments changed; select it again", True)]
            missing = next((i for i, a in enumerate(args) if not a and not spec[i].get("optional")), None)
            if missing is not None:
                return [toast(f"{it['title']} needs {spec[missing].get('placeholder', 'an argument')}", True)]
        if it.get("_confirm"):
            return self._confirmation(it, args)
        return self._execute(it, args)

    def _confirmation(self, it, args):
        now = time.monotonic()
        token = secrets.token_urlsafe(24)
        with self._confirm_lock:
            if "_selection" in it and self.ctx.find(it["id"], it["_selection"]) is None:
                # The originating run may still be reading its header while a
                # new query clears old forms. Do not register one afterwards.
                return [toast("That selection is no longer current", True)]
            self.pending_confirmations = {k: v for k, v in self.pending_confirmations.items() if v[2] > now}
            if len(self.pending_confirmations) >= 32:
                self.pending_confirmations.pop(next(iter(self.pending_confirmations)))
            self.pending_confirmations[token] = (dict(it), list(args), now + CONFIRM_FOR)
        note = "Allow searches through this list script for five minutes." if it.get("_mode") == "list" else "Run this script with the arguments shown below."
        return [form("confirm-script:" + token, "Run " + it["title"] + "?", [
            {"type": "info", "label": note},
            {"type": "info", "label": it["_path"]},
            {"type": "info", "label": "Arguments: " + repr(args)},
        ], submit="Run", icon=it.get("icon", ""))]

    def submit(self, form_id, values):
        token = form_id.partition(":")[2]
        with self._confirm_lock:
            pending = self.pending_confirmations.pop(token, None)
        if pending is None or pending[2] <= time.monotonic():
            return [toast("Confirmation expired; select the script again", True)]
        shown, args, _ = pending
        # The confirmation names a script and its arguments, not its rank on
        # the results page. Leaving the query discards all outstanding forms.
        current = self._current(shown)
        if current is None or current["_identity"] != shown["_identity"]:
            return [toast("The script changed; select it again to confirm", True)]
        return self._execute(current, args)

    def _execute(self, it, args):
        if it.get("_mode") == "list":
            if it.get("_confirm"):
                with self._confirm_lock:
                    now = time.monotonic()
                    self.confirmed_lists = {k: v for k, v in self.confirmed_lists.items() if v[1] > now}
                    self.confirmed_lists[it["_path"]] = (it["_identity"], now + CONFIRM_FOR)
            return [{"type": "query", "q": (it["_prefix"] + " ") if it["_prefix"] else ""}]
        argv = [it["_path"]] + args
        mode = it.get("_mode", "silent")
        if mode == "silent":
            util.spawn(argv, cwd=it["_dir"])
            return [close()]
        try:
            code, stdout, stderr = util.communicate(argv, timeout=30, cwd=it["_dir"], max_output=MAX_OUTPUT)
        except subprocess.TimeoutExpired:
            return [toast(f"{it['title']} took longer than 30 seconds", True)]
        except OSError as e:
            return [toast(f"{it['title']}: {e.strerror}", True)]
        except util.OutputLimitExceeded:
            return [toast(f"{it['title']} produced too much output", True)]
        text = (stdout + (("\n" + stderr) if code != 0 else ""))[:MAX_OUTPUT].rstrip()
        if mode == "fullOutput":
            return [detail(it["title"], _strip_ansi(text) or "(no output)", icon=it["icon"],
                           actions=[action("copy", "Copy output", "󰆏", "ctrl+c")])]
        last = (_strip_ansi(text).splitlines() or ["Done"])[-1]
        return [toast(last, code != 0)] + ([] if code != 0 else [close()])

    def _row(self, it, aid):
        act = it["_row_action"]
        if aid == "copy":
            util.copy(it["title"])
            return [toast("Copied")]
        if aid != "default":
            return []
        if isinstance(act.get("open"), str):
            target = act["open"]
            if target.startswith("file://"):
                try:
                    url = urllib.parse.urlsplit(target)
                except ValueError:
                    return [toast("Invalid file URL", True)]
                if url.netloc not in ("", "localhost") or not url.path.startswith("/") or url.query or url.fragment:
                    return [toast("Expected a local file URL", True)]
                target = urllib.parse.unquote(url.path)
            if "\x00" in target or not (os.path.isabs(target) or util.is_http_url(target)):
                return [toast("Expected a web address or absolute file path", True)]
            util.open_target(target)
        elif isinstance(act.get("copy"), str):
            util.copy(act["copy"])
        elif isinstance(act.get("paste"), str):
            return [paste_after_close(util.prepare_paste, act["paste"])]
        elif isinstance(act.get("run"), list) and act["run"] and act["run"][0] \
                and all(isinstance(a, str) and "\x00" not in a for a in act["run"]):
            util.spawn(act["run"])
        else:
            return [toast("This row has nothing to do", True)]
        return [close()]


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
