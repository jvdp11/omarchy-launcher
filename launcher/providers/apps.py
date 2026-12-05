"""Applications, and the open windows to switch to."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import Provider, action, close, item, launch_app, toast
from .. import util


def desktop_id(value):
    return isinstance(value, str) and value not in ("", ".", "..", ".desktop") \
        and len(value) <= 255 and not re.search(r"[/\x00-\x1f\x7f]", value)


def desktop_file(app_id):
    """Resolve the desktop ID using XDG precedence and subdirectory IDs."""
    if not desktop_id(app_id):
        return None
    filename = app_id if app_id.endswith(".desktop") else app_id + ".desktop"
    home = os.environ.get("XDG_DATA_HOME") or str(util.HOME / ".local/share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for base in [home, *data_dirs.split(":")]:
        if not os.path.isabs(base):
            continue
        root = Path(base) / "applications"
        direct = root / filename
        if direct.is_file():
            return direct
        if "-" in filename:
            for directory, subdirs, files in os.walk(root):
                prefix = str(Path(directory).relative_to(root)).replace(os.sep, "-")
                prefix = "" if prefix == "." else prefix + "-"
                subdirs[:] = sorted(d for d in subdirs if filename.startswith(prefix + d + "-"))
                if prefix and filename[len(prefix):] in files:
                    candidate = Path(directory) / filename[len(prefix):]
                    if candidate.is_file():
                        return candidate
    return None


class Apps(Provider):
    """The app list comes from the shell (Omarchy's own app library), so hidden
    entries stay hidden and launching shows Omarchy's launch feedback."""

    id = "apps"
    name = "Applications"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.entries: list[dict] = []

    def set_apps(self, apps: list) -> None:
        out = []
        for a in apps if isinstance(apps, list) else []:
            if not isinstance(a, dict) or not desktop_id(a.get("id")):
                continue
            app_id = a["id"]
            name = str(a.get("name") or app_id)
            command = a.get("command")
            executable = os.path.basename(command[0]) if isinstance(command, list) and command and isinstance(command[0], str) else ""
            keywords = [str(a.get("generic") or ""), executable]
            if isinstance(a.get("keywords"), list):
                keywords += [k for k in a["keywords"] if isinstance(k, str) and k]
            out.append(item("apps", app_id, name,
                            subtitle=str(a.get("comment") or a.get("generic") or ""),
                            appIcon=str(a.get("icon") or ""), accessory="Application",
                            _app=app_id, _command=command if isinstance(command, list) else [],
                            _keywords=[k for k in keywords if k]))
            for act in a["actions"] if isinstance(a.get("actions"), list) else []:
                if not isinstance(act, dict) or not desktop_id(act.get("id")):
                    continue
                # Encode an action as a separate tuple; it cannot replace a desktop ID with a '#'.
                key = "action/" + json.dumps([app_id, act["id"]], separators=(",", ":"), ensure_ascii=False)
                out.append(item("apps", key, f"{name}: {act.get('name') or act['id']}",
                                appIcon=str(act.get("icon") or a.get("icon") or ""), accessory="Application",
                                _keywords=[name], _app=app_id, _action=str(act["id"]), _sub=True))
        self.entries = out

    def search(self, q, scoped):
        found = self.rank(q, self.entries)
        # An app's own actions ("New Private Window") only when asked for closely.
        return [it for it in found if not it.get("_sub") or it["score"] >= 700]

    def browse(self):
        return [it for it in self.entries if not it.get("_sub")]

    def resolve(self, item_id):
        for it in self.entries:
            if it["id"] == item_id:
                return it
        # Older favourites/aliases used <desktop-id>#<action-id>.
        for it in self.entries:
            if it.get("_sub") and item_id == f"apps:{it['_app']}#{it['_action']}":
                return dict(it, id=item_id)
        return None

    def actions(self, it):
        return [action("default", "Open", "󰏌"),
                action("files", "Show desktop file", "󰉋", "ctrl+o"),
                action("copy-id", "Copy desktop id", "󰆏", "ctrl+shift+c")]

    def run(self, it, aid, arg):
        app_id = it.get("_app") or it["id"].split(":", 1)[1]
        if aid == "copy-id":
            util.copy(app_id)
            return [toast("Copied " + app_id)]
        if aid == "files":
            path = desktop_file(app_id)
            if path:
                util.open_target(str(path.parent))
                return [close()]
            return [toast("Desktop file not found", True)]
        if aid != "default":
            return []
        return [launch_app(app_id, it["title"], it.get("_action", "")), close()]


class Windows(Provider):
    id = "windows"
    name = "Windows"
    prefix = "win"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.clients: list[dict] = []

    def available(self):
        return util.have("hyprctl")

    def refresh(self):
        raw = util.run(["hyprctl", "clients", "-j"], timeout=2)
        try:
            clients = json.loads(raw) if raw else []
        except ValueError:
            clients = []
        items = []
        for c in clients if isinstance(clients, list) else []:
            if not isinstance(c, dict) or not c.get("mapped", True) or not util.window_address(c.get("address")):
                continue
            cls = str(c.get("class") or c.get("initialClass") or "")
            title = str(c.get("title") or cls)
            ws = c.get("workspace", {}) if isinstance(c.get("workspace"), dict) else {}
            items.append(item("windows", util.window_address(c["address"]), title or cls,
                              subtitle=f"{cls} · workspace {ws.get('name', '?')}",
                              appIcon=_icon_for_class(cls), accessory="Window", recordable=False,
                              _keywords=[cls, str(c.get("initialTitle") or "")],
                              _pid=c.get("pid"),
                              _focus=c["focusHistoryID"] if isinstance(c.get("focusHistoryID"), int) else 99))
        self.clients = items

    def search(self, q, scoped):
        found = self.rank(q, self.clients)
        for it in found:
            # Below apps with the same name: typing "zen" opens… the app list first.
            it["score"] -= 40
        return found

    def browse(self):
        return sorted(self.clients, key=lambda it: it.get("_focus", 99))

    def actions(self, it):
        return [action("default", "Switch to window", "󰖯"),
                action("here", "Move to this workspace", "󱂬", "ctrl+enter"),
                action("close", "Close window", "󰅖", "ctrl+w")]

    def run(self, it, aid, arg):
        address = util.window_address(it["id"].split(":", 1)[1])
        if not address or aid not in ("default", "here", "close"):
            return []
        self.refresh()
        if not any(row["id"] == it["id"] and row["_pid"] == it["_pid"] for row in self.clients):
            return [toast("That window is gone", True), {"type": "refresh"}]
        addr = "address:" + address
        selector = f'window = "{addr}"'
        if aid == "close":
            if not util.hypr_dispatch(f"hl.dsp.window.close({{ {selector} }})", "closewindow", addr):
                return [toast("Could not close that window", True)]
            self.clients = [c for c in self.clients if c["id"] != it["id"]]
            return [toast("Closed " + it["title"]), {"type": "refresh"}]
        if aid == "here" and not util.hypr_dispatch(f'hl.dsp.window.move({{ workspace = "+0", {selector} }})',
                                                   "movetoworkspace", f"+0,{addr}"):
            return [toast("Could not move that window", True)]
        if not util.hypr_dispatch(f"hl.dsp.focus({{ {selector} }})", "focuswindow", addr):
            return [toast("Could not focus that window", True)]
        return [close()]


def _icon_for_class(cls: str) -> str:
    # Most apps name their icon after the window class; web apps and a few
    # others don't, and the overlay falls back to a generic icon for those.
    c = cls.strip()
    known = {"foot": "foot", "Alacritty": "Alacritty", "com.mitchellh.ghostty": "com.mitchellh.ghostty",
             "zen": "zen-browser", "teams-for-linux": "teams-for-linux"}
    if c in known:
        return known[c]
    if c.startswith("teams-"):
        return "teams-for-linux"
    return c.lower() if re.fullmatch(r"[\w.-]{1,255}", c) else ""
