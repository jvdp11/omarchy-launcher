"""Where work happens: herdr spaces and project folders."""

from __future__ import annotations

import glob
import json
import os
import re
import threading
import time

from . import Provider, action, close, item, toast
from .. import util

SPACES_CONF = util.HOME / ".config/herdr/spaces.conf"


def read_spaces_conf() -> list[dict]:
    """Read the label and folder from each non-comment line of spaces.conf."""
    out = []
    try:
        lines = util.read_bounded(SPACES_CONF).decode().splitlines()
    except (OSError, ValueError):
        return out
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 2)
        out.append({"label": parts[0], "folder": parts[1] if len(parts) > 1 else ""})
    return out


def focus_herdr_window() -> None:
    """Bring the terminal running herdr forward, or open one."""
    raw = util.run(["hyprctl", "clients", "-j"], timeout=2)
    try:
        clients = json.loads(raw) if raw else []
    except ValueError:
        clients = []
    if not isinstance(clients, list):
        clients = []
    clients = [c for c in clients if isinstance(c, dict)]
    for c in sorted(clients, key=lambda c: c["focusHistoryID"] if isinstance(c.get("focusHistoryID"), int) else 99):
        address = util.window_address(c.get("address"))
        if not address:
            continue
        if re.match(r"^[\w.-]+: ", str(c.get("title") or "")) and c.get("class") in ("foot", "Alacritty", "kitty",
                                                                                      "com.mitchellh.ghostty"):
            target = "address:" + address
            if util.hypr_dispatch(f'hl.dsp.focus({{ window = "{target}" }})', "focuswindow", target):
                return
    util.spawn(["omarchy-launch-terminal-herdr"])


class Herdr(Provider):
    id = "herdr"
    name = "herdr spaces"
    prefix = "hs"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []

    def available(self):
        return util.have("herdr")

    def refresh(self):
        running = {}
        raw = util.run(["herdr", "workspace", "list"], timeout=3)
        try:
            for w in json.loads(raw)["result"]["workspaces"]:
                if isinstance(w, dict) and isinstance(w.get("label"), str) and w["label"]:
                    running.setdefault(w["label"], w)
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
        items = []
        conf = read_spaces_conf()
        for sp in conf:
            w = running.get(sp["label"])
            items.append(item("herdr", sp["label"], sp["label"], subtitle=util.tilde(util.expand(sp["folder"])),
                              icon="󱂬", accessory="Running" if w else "herdr space",
                              _keywords=["herdr", "space", sp["folder"]], _label=sp["label"],
                              _ws=w.get("workspace_id") if w else "", _agent=w.get("agent_status", "") if w else "",
                              _folder=str(util.expand(sp["folder"])) if sp["folder"] else ""))
        known = {sp["label"] for sp in conf}
        for label, w in running.items():
            if label and label not in known:
                items.append(item("herdr", label, label, subtitle="herdr workspace", icon="󱂬",
                                  accessory="Running", _keywords=["herdr"], _label=label,
                                  _ws=w.get("workspace_id", ""), _folder=""))
        self.items = items

    def search(self, q, scoped):
        found = self.rank(q, self.items)
        for it in found:
            if it.get("_agent") == "working":
                it["accessory"] = "Agent working"
        return found

    def browse(self):
        return self.items

    def resolve(self, item_id):
        for it in self.items:
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        acts = [action("default", "Go to space", "󱂬")]
        if it.get("_folder"):
            if util.have("herdr-spaces"):
                acts.append(action("new", "New project in this space…", "󰐕", "ctrl+n"))
            acts.append(action("files", "Open folder", "󰉋", "ctrl+o"))
        return acts

    def run(self, it, aid, arg):
        if aid == "files":
            util.open_target(it["_folder"])
            return [close()]
        if aid == "new":
            if it["_label"].startswith("-") or "\x00" in it["_label"]:
                return [toast("That space label is not a valid command argument", True)]
            if not arg:
                return [{"type": "arg", "item": it["id"], "action": "new", "placeholder": "Project name",
                         "title": f"New project in {it['_label']}"}]
            name = re.sub(r"[^\w.-]+", "-", arg.strip()).strip("-")
            if not name or name in (".", "..") or len(name.encode("utf-8")) > 255:
                return [toast("That name doesn't work as a folder", True)]
            ok, out = util.run_ok(["herdr-spaces", "new", it["_label"], name], timeout=20)
            if not ok:
                return [toast((out.splitlines() or ["herdr-spaces failed"])[-1], True)]
            focus_herdr_window()
            return [close()]
        if not it.get("_ws") and util.have("herdr-spaces"):
            # Not running yet: herdr-spaces creates the missing ones.
            util.run_ok(["herdr-spaces"], timeout=20)
            time.sleep(0.3)
            self.refresh()
            it = self.resolve(it["id"]) or it
        if it.get("_ws"):
            ws = str(it["_ws"])
            if ws.startswith("-") or "\x00" in ws:
                return [toast("Invalid workspace id", True)]
            ok, _ = util.run_ok(["herdr", "workspace", "focus", ws], timeout=3)
            if not ok:
                return [toast("Could not focus that workspace", True)]
        focus_herdr_window()
        return [close()]


class Projects(Provider):
    id = "projects"
    name = "Projects"
    prefix = "pj"
    slow = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []
        self.scanned = 0.0
        self._roots = tuple(self.settings.get("projects.roots", []))
        self._scan_lock = threading.Lock()

    def refresh(self):
        with self._scan_lock:
            roots = tuple(self.settings.get("projects.roots", []))
            if roots == self._roots and self.items and time.monotonic() - self.scanned < 30:
                return
            seen = set()
            items = []
            for pattern in roots:
                for path in sorted(glob.glob(str(util.expand(pattern)))):
                    if not os.path.isdir(path) or path in seen or os.path.basename(path).startswith("."):
                        continue
                    seen.add(path)
                    name = os.path.basename(path)
                    parent = os.path.basename(os.path.dirname(path))
                    is_git = os.path.isdir(os.path.join(path, ".git"))
                    items.append(item("projects", path, name, subtitle=util.tilde(path), icon="󰊢" if is_git else "󰉋",
                                      accessory="Project", _keywords=[parent], _path=path))
            self.items = items
            self._roots = roots
            self.scanned = time.monotonic()

    def _current_items(self):
        if self._roots != tuple(self.settings.get("projects.roots", [])):
            self.refresh()
        return self.items

    def search(self, q, scoped):
        return self.rank(q, self._current_items(), minimum=1 if scoped else 500)

    def browse(self):
        return self._current_items()

    def resolve(self, item_id):
        # Home/history resolution runs on the message loop; never glob there.
        if self._roots != tuple(self.settings.get("projects.roots", [])):
            return None
        for it in self.items:
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        names = {"terminal": ("Open terminal here", "󰆍"), "editor": ("Open in editor", "󰷈"),
                 "files": ("Open folder", "󰉋")}
        first = self.settings.get("projects.open", "terminal")
        if first not in names:
            first = "terminal"
        order = [first] + [k for k in ("terminal", "editor", "files") if k != first]
        keys = {"terminal": "ctrl+t", "editor": "ctrl+e", "files": "ctrl+o"}
        acts = [dict(action(first, names[first][0], names[first][1]), primary=True)]
        acts += [action(k, names[k][0], names[k][1], keys[k]) for k in order[1:]]
        acts.append(action("copy", "Copy path", "󰆏", "ctrl+shift+c"))
        return acts

    def run(self, it, aid, arg):
        path = it["_path"]
        if aid == "default":
            aid = self.settings.get("projects.open", "terminal")
        if aid == "copy":
            util.copy(path)
            return [toast("Copied " + util.tilde(path))]
        if aid == "editor":
            util.editor(path)
        elif aid == "files":
            util.open_target(path)
        else:
            util.terminal(cwd=path)
        return [close()]
