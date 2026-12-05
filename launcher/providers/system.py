"""The machine: shell commands, processes, keyboard shortcuts, audio, Bluetooth,
Wi-Fi, themes and Azure subscriptions."""

from __future__ import annotations

import json
import os
import re
import signal

from . import Provider, action, close, detail, item, refresh, toast
from .. import match, util


class Shell(Provider):
    id = "shell"
    name = "Shell command"
    prefix = ">"
    in_global = False

    def search(self, q, scoped):
        q = q.strip()
        if not q:
            return [item("shell", "hint", "Type a command to run", icon="󰆍", accessory="Shell",
                         recordable=False, score=1, _hint=True)]
        mode = "background" if self.settings.get("shell.mode") == "background" else "terminal"
        return [item("shell", "run", q, subtitle="Run in a terminal" if mode == "terminal" else "Run in the background",
                     icon="󰆍", accessory="Shell", recordable=False, score=990, _cmd=q, _mode=mode)]

    def actions(self, it):
        if it.get("_hint"):
            return []
        primary = it.get("_mode", "terminal")
        alternate = "background" if primary == "terminal" else "terminal"
        labels = {"terminal": "Run in a terminal", "background": "Run in the background"}
        return [dict(action(primary, labels[primary], "󰆍"), primary=True),
                action(alternate, labels[alternate], "󰆍", "ctrl+enter"),
                action("output", "Run and show the output here", "󰈙", "ctrl+o")]

    def run(self, it, aid, arg):
        if it.get("_hint") or aid not in ("default", "output", "terminal", "background"):
            return []
        cmd = it["_cmd"]
        if aid == "output":
            ok, out = util.run_ok(["bash", "-lc", "--", cmd], timeout=15)
            return [detail(cmd, out or ("(no output)" if ok else "(failed)"), icon="󰆍",
                           actions=[action("copy", "Copy output", "󰆏", "ctrl+c")])]
        if aid == "terminal" or (aid == "default" and it.get("_mode", "terminal") == "terminal"):
            # Keep the window open afterwards so the output can be read.
            # A new line, not "; ": a command ending in "&" or a "# comment" still gets the pause.
            util.terminal(["bash", "-lc", "--", cmd + '\necho; read -rsn1 -p "Press any key to close…"'],
                          cwd=str(util.HOME))
        else:
            util.spawn_shell(cmd, cwd=str(util.HOME))
        return [close()]


class Processes(Provider):
    id = "processes"
    name = "Kill process"
    prefix = "kill"
    in_global = False

    @staticmethod
    def _started(pid):
        # /proc stat starts with PID and a parenthesized comm (which can itself
        # contain spaces and parentheses). Column 22 is the process start time.
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rpartition(")")[2].split()[19])

    def _procs(self) -> list[dict]:
        me = os.getpid()
        uid = os.getuid()
        out = []
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or int(pid) in (me, os.getppid()):
                continue
            try:
                started = self._started(pid)
                st = os.stat(f"/proc/{pid}")
                if st.st_uid != uid:
                    continue
                with open(f"/proc/{pid}/comm") as f:
                    comm = f.read().strip()
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmdline = f.read(1024).replace(b"\0", b" ").decode(errors="replace").strip()
                with open(f"/proc/{pid}/statm") as f:
                    rss_pages = int(f.read().split()[1])
                if self._started(pid) != started:
                    continue
            except (OSError, ValueError, IndexError):
                continue
            mem = rss_pages * os.sysconf("SC_PAGE_SIZE") / 1048576
            out.append(item("processes", pid, comm, subtitle=f"{pid} · {cmdline[:140]}",
                            icon="󰍛", accessory=f"{mem:.0f} MB", recordable=False, _pid=int(pid), _mem=mem, _start=started,
                            _keywords=[cmdline[:200]]))
        return out

    def search(self, q, scoped):
        procs = self._procs()
        if not q.strip():
            return [dict(p, score=int(p["_mem"])) for p in sorted(procs, key=lambda p: -p["_mem"])[:60]]
        return self.rank(q, procs, minimum=500)

    def browse(self):
        return self.search("", True)

    def actions(self, it):
        return [action("default", "Quit (SIGTERM)", "󰅖"), action("kill", "Force kill (SIGKILL)", "󰚌", "ctrl+enter"),
                action("copy", "Copy PID", "󰆏", "ctrl+c")]

    def run(self, it, aid, arg):
        if aid == "copy":
            util.copy(str(it["_pid"]))
            return [toast("Copied PID")]
        if aid not in ("default", "kill"):
            return []
        fd = None
        try:
            fd = os.pidfd_open(it["_pid"])
            if self._started(it["_pid"]) != it["_start"]:
                return [toast("That process has already ended", True), refresh()]
            signal.pidfd_send_signal(fd, signal.SIGKILL if aid == "kill" else signal.SIGTERM)
        except OSError as e:
            return [toast(f"Could not stop {it['title']}: {e.strerror}", True)]
        except (AttributeError, IndexError, ValueError):
            return [toast("Could not verify the process", True)]
        finally:
            if fd is not None:
                os.close(fd)
        return [toast(f"Stopped {it['title']}"), refresh()]


MOD_NAMES = [(64, "Super"), (4, "Ctrl"), (8, "Alt"), (1, "Shift")]


def shortcut_label(modmask: int, key: str) -> str:
    mods = [name for bit, name in MOD_NAMES if modmask & bit]
    key = {"SPACE": "Space", "RETURN": "Enter", "code:13": "4"}.get(key, key)
    if len(key) == 1:
        key = key.upper()
    return " + ".join(mods + [key])


class Keybindings(Provider):
    id = "keybindings"
    name = "Keyboard shortcuts"
    prefix = "keys"
    in_global = False

    def _binds(self):
        raw = util.run(["hyprctl", "binds", "-j"], timeout=2)
        try:
            binds = json.loads(raw) if raw else []
        except ValueError:
            return []
        out = []
        for i, b in enumerate(binds):
            desc = str(b.get("description") or "").strip()
            if not desc or b.get("submap"):
                continue
            label = shortcut_label(int(b.get("modmask") or 0), str(b.get("key") or ""))
            out.append(item("keybindings", f"{i}", desc, subtitle=label, icon="󰌌", accessory=label,
                            recordable=False, _keywords=[label], _label=label))
        return out

    def search(self, q, scoped):
        binds = self._binds()
        if not q.strip():
            return binds
        return self.rank(q, binds)

    def browse(self):
        return self._binds()

    def actions(self, it):
        return [action("default", "Copy shortcut", "󰆏")]

    def run(self, it, aid, arg):
        util.copy(it["_label"])
        return [toast(f"{it['title']}: {it['_label']}")]


class Devices(Provider):
    """Audio outputs and inputs, paired Bluetooth devices, known Wi-Fi networks."""

    id = "devices"
    name = "Audio, Bluetooth and Wi-Fi"
    slow = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []

    def refresh(self):
        items = []
        items += self._audio("sinks", "Audio output", "󰓃")
        items += self._audio("sources", "Microphone", "󰍬")
        items += self._bluetooth()
        items += self._wifi()
        self.items = items

    def _audio(self, kind: str, label: str, icon: str) -> list[dict]:
        if not util.have("pactl"):
            return []
        default = util.run(["pactl", "get-default-" + kind[:-1]], timeout=2).strip()
        try:
            rows = json.loads(util.run(["pactl", "-f", "json", "list", kind], timeout=2) or "[]")
        except ValueError:
            return []
        out = []
        for r in rows:
            name = str(r.get("name") or "")
            if not name or name.endswith(".monitor"):
                continue
            desc = str(r.get("description") or name)
            on = name == default
            out.append(item("devices", f"{kind}:{name}", desc, subtitle=label, icon=icon,
                            accessory="Active" if on else label, recordable=True,
                            _keywords=[label, "audio", "sound"], _kind=kind, _name=name, _on=on))
        return out

    def _bluetooth(self) -> list[dict]:
        if not util.have("bluetoothctl"):
            return []
        out = []
        for line in util.run(["bluetoothctl", "devices", "Paired"], timeout=2).splitlines():
            m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
            if not m:
                continue
            mac, name = m.groups()
            info = util.run(["bluetoothctl", "info", mac], timeout=2)
            on = "Connected: yes" in info
            out.append(item("devices", f"bt:{mac}", name, subtitle="Bluetooth", icon="󰂯" if not on else "󰂱",
                            accessory="Connected" if on else "Bluetooth", _keywords=["bluetooth"],
                            _kind="bt", _mac=mac, _on=on))
        return out

    def _wifi(self) -> list[dict]:
        if not util.have("nmcli"):
            return []
        out = []
        for line in util.run(["nmcli", "-t", "-f", "UUID,NAME,TYPE,ACTIVE", "connection", "show"], timeout=2).splitlines():
            uid, sep, values = line.partition(":")
            if not sep or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", uid):
                continue
            try:
                raw_name, kind, active = values.rsplit(":", 2)
            except ValueError:
                continue
            if kind not in ("802-11-wireless", "wifi", "wireless"):
                continue
            name = re.sub(r"\\([:\\])", r"\1", raw_name)
            on = active == "yes"
            out.append(item("devices", f"wifi:{uid}", name, subtitle="Wi-Fi network", icon="󰖩",
                            accessory="Connected" if on else "Wi-Fi", _keywords=["wifi", "wi-fi", "network"],
                            _kind="wifi", _uuid=uid, _on=on))
        return out

    def search(self, q, scoped):
        return self.rank(q, self.items, minimum=600 if not scoped else 1)

    def resolve(self, item_id):
        for it in self.items:
            if it["id"] == item_id:
                return it
        if item_id.startswith("devices:wifi:"):
            matches = [it for it in self.items if it.get("_kind") == "wifi" and it["title"] == item_id[13:]]
            if len(matches) == 1:
                return dict(matches[0], id=item_id)
        return None

    def actions(self, it):
        kind = it["_kind"]
        if kind in ("sinks", "sources"):
            return [action("default", "Use this " + ("output" if kind == "sinks" else "microphone"), "󰓃")]
        if kind == "bt":
            return [action("default", "Disconnect" if it["_on"] else "Connect", "󰂯")]
        return [action("default", "Disconnect" if it["_on"] else "Connect", "󰖩")]

    def run(self, it, aid, arg):
        if aid != "default":
            return []
        kind = it["_kind"]
        if kind in ("sinks", "sources"):
            ok, out = util.run_ok(["pactl", "--", "set-default-" + kind[:-1], it["_name"]])
            return [toast(("Now using " + it["title"]) if ok else out, not ok), close()]
        if kind == "bt":
            verb = "disconnect" if it["_on"] else "connect"
            util.spawn(["bluetoothctl", verb, it["_mac"]])
            util.notify(("Disconnecting " if it["_on"] else "Connecting ") + it["title"], icon="bluetooth")
            return [close()]
        verb = "down" if it["_on"] else "up"
        uid = it.get("_uuid")
        if not uid:
            return [toast("Search again to refresh Wi-Fi connections", True), refresh()]
        util.spawn(["nmcli", "connection", verb, "uuid", uid])
        return [close()]


class Themes(Provider):
    id = "themes"
    name = "Themes"
    prefix = "theme"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.items: list[dict] = []

    def refresh(self):
        names = [n.strip() for n in util.run(["omarchy-theme-list"], timeout=3).splitlines() if n.strip()]
        current = util.run(["omarchy-theme-current"], timeout=2).strip()
        self.items = [item("themes", n, n, subtitle="Theme", icon="󰸌",
                           accessory="Current" if n.lower() == current.lower() else "Theme",
                           _keywords=["theme"], _name=n) for n in names]

    def search(self, q, scoped):
        return self.rank(q, self.items, minimum=700 if not scoped else 1)

    def browse(self):
        return self.items

    def resolve(self, item_id):
        for it in self.items:
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        return [action("default", "Use theme", "󰸌")]

    def run(self, it, aid, arg):
        util.spawn(["omarchy-theme-set", it["_name"]])
        return [close()]


class Azure(Provider):
    id = "azure"
    name = "Azure subscriptions"
    prefix = "az"

    PROFILE = util.HOME / ".azure/azureProfile.json"

    def available(self):
        return self.PROFILE.exists() and util.have("az")

    def _subs(self):
        try:
            data = json.loads(util.read_bounded(self.PROFILE))
        except (OSError, ValueError, RecursionError):
            return []
        out = []
        subscriptions = data.get("subscriptions") if isinstance(data, dict) else None
        for s in subscriptions if isinstance(subscriptions, list) else []:
            if not isinstance(s, dict) or not isinstance(s.get("id"), str) or not s["id"]:
                continue
            user = s.get("user") if isinstance(s.get("user"), dict) else {}
            out.append(item("azure", s["id"], str(s.get("name") or s["id"]),
                            subtitle=f"Azure subscription · {user.get('name', '')}",
                            icon="󰠅", accessory="Active" if s.get("isDefault") else "Azure",
                            _keywords=["azure", "subscription", s["id"]], _sid=s["id"]))
        return out

    def search(self, q, scoped):
        return self.rank(q, self._subs(), minimum=650 if not scoped else 1)

    def browse(self):
        return self._subs()

    def resolve(self, item_id):
        for it in self._subs():
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        return [action("default", "Switch to this subscription", "󰠅"), action("copy", "Copy id", "󰆏", "ctrl+c")]

    def run(self, it, aid, arg):
        if aid == "copy":
            util.copy(it["_sid"])
            return [toast("Copied the subscription id")]
        ok, out = util.run_ok(["az", "account", "set", "--subscription=" + it["_sid"]], timeout=20)
        return [toast(("Azure: " + it["title"]) if ok else (out.splitlines() or ["az failed"])[-1], not ok)]


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") or n >= 100 else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.0f} TB"


def _duration(seconds: float) -> str:
    m = int(seconds // 60)
    d, h, m = m // 1440, m // 60 % 24, m % 60
    if d:
        return f"{d} day{'s' if d != 1 else ''}, {h} h"
    return f"{h} h {m} min" if h else f"{m} min"


class SystemInfo(Provider):
    """A few facts about this machine, for typing "ip", "disk", "battery" or "uptime".
    Read from the system on the spot, nothing kept; Enter copies the value."""
    id = "sysinfo"
    name = "System info"
    description = "ip, disk, battery, uptime"

    KEYS = {"ip": ("ip", "address", "network"), "disk": ("disk", "space", "storage", "free"),
            "battery": ("battery", "bat", "charge"), "uptime": ("uptime", "boot")}

    def search(self, q, scoped):
        words = q.strip().lower().split()
        if not words:
            return []
        wanted = [k for k, keys in self.KEYS.items()
                  if any(w and any(key.startswith(w) for key in keys) and len(w) >= 2 for w in words)]
        out = []
        for kind in wanted:
            exact = any(w in self.KEYS[kind] for w in words)
            for it in getattr(self, "_" + kind)():
                out.append(dict(it, score=960 if exact else 700))
        return out

    def _ip(self) -> list[dict]:
        out = []
        try:
            links = json.loads(util.run(["ip", "-j", "-4", "addr"], timeout=2) or "[]")
        except ValueError:
            links = []
        for link in links:
            name = str(link.get("ifname", ""))
            if name == "lo" or name.startswith(("docker", "br-", "veth", "virbr")):
                continue
            for a in link.get("addr_info") or []:
                ip = str(a.get("local", ""))
                if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
                    continue
                label = "Tailscale" if name.startswith("tailscale") else f"IP address · {name}"
                out.append(item("sysinfo", "ip:" + ip, ip, subtitle=label, icon="󰩟", accessory="System",
                                recordable=False, _copy=ip))
        return out

    def _disk(self) -> list[dict]:
        import shutil
        out, seen = [], set()
        for label, path in (("System", "/"), ("Home", str(util.HOME))):
            try:
                u = shutil.disk_usage(path)
            except OSError:
                continue
            # Home on the same disk as the system (btrfs subvolumes have their own
            # device numbers, so compare what the disk reports): one row is enough.
            if (u.total, u.free) in seen:
                continue
            seen.add((u.total, u.free))
            free = _size(u.free)
            out.append(item("sysinfo", "disk:" + path, f"{free} free",
                            subtitle=f"{label} ({util.tilde(path)}) · {_size(u.total)} · {round(100 * u.used / u.total)}% used",
                            icon="󰋊", accessory="System", recordable=False, _copy=free))
        return out

    def _battery(self) -> list[dict]:
        out = []
        base = "/sys/class/power_supply"
        try:
            names = sorted(n for n in os.listdir(base) if n.startswith("BAT"))
        except OSError:
            return []
        for name in names:
            try:
                with open(os.path.join(base, name, "capacity")) as f:
                    pct = int(f.read().strip())
                with open(os.path.join(base, name, "status")) as f:
                    status = f.read().strip()
            except (OSError, ValueError):
                continue
            out.append(item("sysinfo", "battery:" + name, f"{pct}%", subtitle=f"Battery · {status}",
                            icon="󰁹", accessory="System", recordable=False, _copy=f"{pct}%"))
        return out

    def _uptime(self) -> list[dict]:
        try:
            with open("/proc/uptime") as f:
                seconds = float(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            return []
        import time as _time
        since = _time.strftime("%a %d %b %H:%M", _time.localtime(_time.time() - seconds))
        text = _duration(seconds)
        return [item("sysinfo", "uptime", f"Up {text}", subtitle=f"Since {since}", icon="󰅐",
                     accessory="System", recordable=False, _copy=text)]

    def actions(self, it):
        return [action("default", "Copy", "󰆏")]

    def run(self, it, aid, arg):
        util.copy(it.get("_copy", it["title"]))
        return [toast("Copied " + it.get("_copy", it["title"])), close()]
