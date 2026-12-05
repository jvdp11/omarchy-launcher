"""1Password: find an item, copy its password, username or one-time code.

Only titles, vaults and URLs are kept, in memory; secrets are fetched when you
pick one, copied with wl-copy's --sensitive flag (so Omarchy's clipboard
history skips them) and cleared after the configured number of seconds.

`op` asks the 1Password app for permission once per session (the backend's,
which lasts as long as the shell). Asking needs the keyboard, which the overlay
holds, so whenever op might ask, the launcher closes first and comes back when
the list is there. It never pops up an authorization prompt on its own.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time

from . import Provider, action, close, item, toast
from .. import util

CATEGORY_ICONS = {"LOGIN": "󰌆", "PASSWORD": "󰌆", "API_CREDENTIAL": "󰯄", "SSH_KEY": "󰣀", "SECURE_NOTE": "󰎞",
                  "CREDIT_CARD": "󰆛", "SERVER": "󰒋", "DATABASE": "󰆼", "IDENTITY": "󰀉"}
# Some 1Password templates define these IDs without a purpose tag.
# Values are the section ID (empty for the item's root fields).
UNTAGGED_CREDENTIALS = {
    "DATABASE": {"password": "", "username": ""},
    "SERVER": {"password": "", "username": ""},
    "API_CREDENTIAL": {"username": ""},
    "IDENTITY": {"username": "internet"},
}


def op_run(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Keep op's authorization session; isolate its process group where supported."""
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            **({"process_group": 0} if sys.version_info >= (3, 11) else {}))
    code, out, err = util.collect_output(proc, timeout, util.MAX_OUTPUT)
    return subprocess.CompletedProcess(argv, code, out, err)


def op_argv(account: str, *args) -> list[str]:
    # No setsid here: the backend leads a session of its own (bin/launcher),
    # so every op call shares one authorization, like commands in a terminal.
    argv = ["op"] + list(args)
    if account:
        if "\x00" in account:
            raise ValueError("Invalid 1Password account")
        argv += ["--account=" + account]
    return argv


class OnePassword(Provider):
    id = "onepassword"
    name = "1Password"
    prefix = "1p"
    slow = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []
        self.loaded_at = 0.0
        self.loaded_account = None
        self.error = ""
        self._loading = threading.Lock()

    def available(self):
        return util.have("op")

    def _fresh(self):
        return (self.loaded_at and time.monotonic() - self.loaded_at < 600
                and self.loaded_account == self.settings.get("onepassword.account", ""))

    def _active(self, account):
        self.settings.reload()
        return (self.settings.source(self.id).get("enabled", True)
                and account == self.settings.get("onepassword.account", ""))

    def _load(self, may_ask: bool = False, expected_account=None) -> None:
        with self._loading:
            account = self.settings.get("onepassword.account", "")
            if expected_account is not None and (expected_account != account or not self._active(account)):
                return
            if account != self.loaded_account:
                self.items = []
                self.loaded_at = 0.0
                self.loaded_account = account
            if self._fresh():
                return
            # A failed refresh must not keep showing an old vault's contents.
            self.items = []
            self.loaded_at = 0.0
            # whoami never prompts. Not authorized yet: with the overlay open
            # that becomes an Unlock row (may_ask False); after it has closed,
            # the list call below lets op ask.
            try:
                who = op_run(op_argv(account, "whoami"), 8)
                ok, msg = who.returncode == 0, who.stderr.strip()
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                ok, msg = False, str(e)
            if not ok and not may_ask:
                self.error = (msg.splitlines() or ["not signed in"])[-1]
                return
            try:
                out = op_run(op_argv(account, "item", "list", "--format", "json"), 60)
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                self.error = str(e)
                return
            if out.returncode != 0:
                self.error = (out.stderr.strip().splitlines() or ["op failed"])[-1]
                return
            try:
                rows = json.loads(out.stdout or "[]")
            except (ValueError, RecursionError):
                rows = None
            if not isinstance(rows, list):
                self.error = "Could not read the item list"
                return
            items = []
            for r in rows:
                uid = r.get("id") if isinstance(r, dict) else None
                if not isinstance(uid, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,128}", uid):
                    continue
                cat = str(r.get("category") or "")
                urls = r.get("urls")
                urls = [u["href"] for u in urls if isinstance(u, dict) and util.is_http_url(u.get("href"))
                        ] if isinstance(urls, list) else []
                vault = str(r["vault"].get("name") or "") if isinstance(r.get("vault"), dict) else ""
                sub = " · ".join(x for x in [vault, str(r.get("additional_information") or "")] if x)
                items.append(item("onepassword", r["id"], str(r.get("title") or "(untitled)"), subtitle=sub,
                                  icon=CATEGORY_ICONS.get(cat, "󰌆"), accessory="1Password", recordable=False,
                                  _keywords=[str(r.get("additional_information") or "")] + urls,
                                  _uid=uid, _urls=urls, _account=account, _category=cat))
            self.items = items
            self.loaded_at = time.monotonic()
            self.error = ""

    def search(self, q, scoped):
        if scoped:
            self._load()
            if not self.loaded_at:
                return [item("onepassword", "unlock", "Unlock 1Password",
                             subtitle="Enter: 1Password asks to allow the launcher, then it comes back with your items",
                             icon="󰌾", accessory="1Password", recordable=False, score=1, _unlock=True,
                             _account=self.settings.get("onepassword.account", ""))]
            if self.loaded_account == self.settings.get("onepassword.account", "") and not q.strip():
                primary = self._primary()
                return [dict(it, score=1, _primary=primary) for it in sorted(self.items, key=lambda i: i["title"].lower())]
        # In the normal search only once the list is there, and only close matches.
        if not self._fresh():
            return []
        primary = self._primary()
        return [dict(it, _primary=primary) for it in self.rank(q, self.items, minimum=1 if scoped else 700)]

    def _primary(self):
        primary = self.settings.get("onepassword.primary", "password")
        return primary if primary in ("password", "username", "otp") else "password"

    def resolve(self, item_id):
        if not self._fresh():
            return None
        for it in self.items:
            if it["id"] == item_id:
                return dict(it, _primary=self._primary())
        return None

    def actions(self, it):
        if it.get("_unlock"):
            return [action("default", "Unlock", "󰌾")]
        primary = it.get("_primary") or self._primary()
        acts = {
            "password": action("password", "Copy password", "󰌆"),
            "username": action("username", "Copy username", "󰀄"),
            "otp": action("otp", "Copy one-time code", "󰦯"),
        }
        if primary not in acts:
            primary = "password"
        order = [primary] + [k for k in acts if k != primary]
        out = [dict(acts[primary], primary=True)]
        shortcuts = {"password": "ctrl+c", "username": "ctrl+u", "otp": "ctrl+o"}
        for k in order[1:]:
            out.append(dict(acts[k], shortcut=shortcuts[k]))
        if it.get("_urls"):
            out.append(action("url", "Open website", "󰖟", "ctrl+enter"))
        out.append(action("app", "Show in 1Password", "󰌾", "ctrl+shift+o"))
        return out

    def run(self, it, aid, arg):
        if not self._active(it.get("_account")):
            return [toast("The 1Password account changed; search again", True)]
        if it.get("_unlock"):
            threading.Thread(target=self._unlock, args=(it["_account"],), daemon=True).start()
            return [close()]
        if aid == "app":
            # An intentional application deep link, never a URL from a row.
            if not re.fullmatch(r"[a-zA-Z0-9]{1,128}", it["_uid"]):
                return [toast("Invalid 1Password item", True)]
            util.app(["xdg-open", f"onepassword://view-item/?i={it['_uid']}"])
            return [close()]
        if aid == "url":
            if not it.get("_urls"):
                return []
            util.open_target(it["_urls"][0])
            return [close()]
        if aid == "default":
            aid = it.get("_primary") or self._primary()
        if aid not in ("password", "username", "otp"):
            return []
        # Close first: if op has to ask for authorization, its dialog needs the
        # keyboard, which the overlay holds while it is open.
        threading.Thread(target=self._copy, args=(it, aid), daemon=True).start()
        return [close()]

    def _unlock(self, account) -> None:
        time.sleep(0.3)
        if not self._active(account):
            return
        self.loaded_at = 0.0
        self._load(may_ask=True, expected_account=account)
        if not self._active(account):
            return
        if self.loaded_at:
            prefix = self.ctx.prefix_of(self)
            try:
                util.spawn(["omarchy-shell", "shell", "summon", "jvdp.launcher", json.dumps({"query": prefix + " "})])
            except util.ActionUnavailable as e:
                util.notify("1Password", str(e), icon="1password")
        else:
            util.notify("1Password", self.error or "Could not list your items", icon="1password")

    def _copy(self, it: dict, aid: str) -> None:
        time.sleep(0.3)
        if not self._active(it["_account"]):
            return
        uid = it["_uid"]
        if aid == "otp":
            args = ["item", "get", uid, "--otp"]
        elif aid == "username":
            args = ["item", "get", uid, "--fields", "type=string", "--format", "json"]
        else:
            args = ["item", "get", uid, "--fields", "type=concealed", "--reveal", "--format", "json"]
        try:
            out = op_run(op_argv(it["_account"], *args), 60)
        except (OSError, ValueError, subprocess.SubprocessError):
            util.notify("1Password", "Could not read the selected field", icon="1password")
            return
        if out.returncode != 0:
            util.notify("1Password", "Could not read the selected field", icon="1password")
            return
        value = out.stdout.strip()
        if aid != "otp":
            value = _field_value(value, aid, it.get("_category", ""))
        if not value:
            what = {"otp": "one-time code", "username": "username"}.get(aid, "password")
            util.notify("1Password", f"{it['title']} has no {what}", icon="1password")
            return
        if not self._active(it["_account"]):
            return
        seconds = max(0, min(600, int(self.settings.get("onepassword.clearAfter", 30))))
        try:
            util.copy(value, sensitive=True, expires_in=seconds)
        except util.ActionUnavailable as e:
            util.notify("1Password", str(e), icon="1password")
            return
        what = {"otp": "One-time code", "username": "Username"}.get(aid, "Password")
        util.notify(f"{what} copied", f"{it['title']}" + (f" · expires in {seconds}s" if seconds else ""),
                    icon="1password")


def _field_value(raw: str, field: str, category: str) -> str:
    """Use only the requested built-in field, never an arbitrary concealed field."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return ""
    rows = data if isinstance(data, list) else [data]
    expected_type = "CONCEALED" if field == "password" else "STRING"
    untagged_section = UNTAGGED_CREDENTIALS.get(category, {}).get(field)
    matches = []
    for row in rows:
        if not isinstance(row, dict) or row.get("id") != field or row.get("type") != expected_type:
            continue
        section = row.get("section")
        if section is not None and not isinstance(section, dict):
            continue
        section_id = "" if section is None else section.get("id")
        purpose = row.get("purpose")
        if (purpose == field.upper() and section_id == "") or (
                purpose is None and untagged_section is not None and section_id == untagged_section):
            matches.append(row)
    value = matches[0].get("value") if len(matches) == 1 else None
    return value if isinstance(value, str) else ""
