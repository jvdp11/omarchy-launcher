"""Commands for the other jvdp plugins, each shown only when that plugin is
installed: Snag, Awake, Atmosphere, Netwatch, Clock+ and Weather+."""

from __future__ import annotations

import datetime
import ipaddress
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse

from . import Provider, action, close, detail, form, item, toast
from .. import util

PLUGINS = util.HOME / ".config/omarchy/plugins"
ATMOSPHERE_EFFECTS = ["static", "gradient", "wave", "breathe", "aurora", "sparkle", "comet", "fire", "pulse"]
KEYBOARD_EFFECTS = ["static", "gradient", "wave", "breathe", "aurora", "sparkle", "ripple", "trail"]
DOMAIN = re.compile(r"(?=.{1,253}\Z)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def installed(plugin_id: str) -> bool:
    return (PLUGINS / plugin_id).exists()


def _bin(plugin_id: str, name: str) -> str:
    return str(PLUGINS / plugin_id / "bin" / name)


def cmd(key, title, subtitle, icon, argv=None, keywords=(), arg=None, run=None, plugin=""):
    return item("plugins", key, title, subtitle=subtitle, icon=icon, accessory=plugin,
                _keywords=list(keywords), _argv=argv, _run=run, arg=arg)


class Plugins(Provider):
    id = "plugins"
    name = "Plugin commands"
    description = "Snag, Awake, Atmosphere, Netwatch, Clock+, Weather+"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._meeting_lock = threading.Lock()
        self._meetings = {}
        self._meeting_epoch = 0

    def leave_query(self):
        with self._meeting_lock:
            self._meetings.clear()
            self._meeting_epoch += 1

    def _commands(self) -> list[dict]:
        out = []
        if installed("jvdp.snag"):
            snag = _bin("jvdp.snag", "snag")
            out += [
                cmd("snag", "Download video from clipboard link", "Snag · saves to your downloads", "󰇚",
                    [snag], ["snag", "youtube", "x", "instagram", "tiktok", "save"], plugin="Snag"),
                cmd("snag-gif", "Download clipboard link as GIF", "Snag", "󰵸", [snag, "--as", "gif"],
                    ["snag", "gif"], plugin="Snag"),
                cmd("snag-audio", "Download clipboard link as audio", "Snag", "󰎆", [snag, "--as", "audio"],
                    ["snag", "mp3", "audio"], plugin="Snag"),
                cmd("snag-url", "Download video from…", "Snag · paste or type a link", "󰇚", None, ["snag"],
                    arg={"placeholder": "Link to a post"}, run="snag-url", plugin="Snag"),
                cmd("snag-panel", "Snag downloads", "Snag · open the panel", "󰇚",
                    ["omarchy-shell", "shell", "toggle", "jvdp.snag"], ["snag", "downloads"], plugin="Snag"),
            ]
        if installed("jvdp.awake"):
            awake = _bin("jvdp.awake", "omarchy-awake")
            for dur, label in (("1h", "1 hour"), ("4h", "4 hours"), ("8h", "8 hours"), ("on", "until turned off")):
                out.append(cmd(f"awake-{dur}", f"Stay awake {label}", "Awake · no screen lock or sleep", "󰅶",
                               [awake, dur], ["awake", "caffeine", "coffee", "keep awake", "sleep"], plugin="Awake"))
            out += [
                cmd("awake-off", "Allow sleep again", "Awake · turn it off", "󰛊", [awake, "off"],
                    ["awake", "caffeine", "off"], plugin="Awake"),
                cmd("awake-for", "Stay awake for…", "Awake · e.g. 90m, 2h, +30m", "󰅶", None, ["awake", "caffeine"],
                    arg={"placeholder": "Duration, e.g. 90m"}, run="awake-for", plugin="Awake"),
            ]
        if util.have("atmosphere") or installed("jvdp.atmosphere"):
            atm = "atmosphere"
            out += [
                cmd("atm-toggle", "Lights on/off", "Atmosphere · keyboard and case", "󰌵", [atm, "toggle"],
                    ["atmosphere", "rgb", "lights", "led"], plugin="Atmosphere"),
                cmd("atm-snow", "Snow on the screens", "Atmosphere · toggle", "󰖘", [atm, "snow", "toggle"],
                    ["atmosphere", "snow", "winter"], plugin="Atmosphere"),
                cmd("atm-party", "Party lights", "Atmosphere · toggle", "󰙯", [atm, "party", "toggle"],
                    ["atmosphere", "party", "disco"], plugin="Atmosphere"),
            ]
            for e in ATMOSPHERE_EFFECTS:
                out.append(cmd(f"atm-case-{e}", f"Case lighting: {e}", "Atmosphere · effect", "󰸌",
                               [atm, "effect", e], ["atmosphere", "rgb", "effect", "case", "fans"], plugin="Atmosphere"))
            for e in KEYBOARD_EFFECTS:
                out.append(cmd(f"atm-kb-{e}", f"Keyboard lighting: {e}", "Atmosphere · effect", "󰌌",
                               [atm, "keyboard", "effect", e], ["atmosphere", "rgb", "effect", "keyboard"],
                               plugin="Atmosphere"))
        if installed("jvdp.netwatch") and os.path.exists("/usr/local/lib/omarchy-netwatch/netwatch-block"):
            out += [
                cmd("nw-block", "Block a domain…", "Netwatch · system-wide, asks for your password", "󰒃", None,
                    ["netwatch", "block", "firewall", "dns", "ads"], arg={"placeholder": "example.com"},
                    run="nw-block", plugin="Netwatch"),
                cmd("nw-unblock", "Unblock a domain…", "Netwatch", "󰒄", None, ["netwatch", "unblock"],
                    arg={"placeholder": "example.com"}, run="nw-unblock", plugin="Netwatch"),
                cmd("nw-panel", "Network monitor", "Netwatch · connections, map, log", "󰛳",
                    ["omarchy-shell", "shell", "toggle", "jvdp.netwatch"], ["netwatch", "network", "connections"],
                    plugin="Netwatch"),
            ]
        if installed("jvdp.clock"):
            out += [
                cmd("agenda", "Today's agenda", "Clock+ · calendar events", "󰃭", None,
                    ["calendar", "agenda", "meetings", "events", "today", "clock"], run="agenda", plugin="Clock+"),
                dict(cmd("join", "Review next meeting", "Clock+ · check the event and link before joining", "󰤙", None,
                         ["meeting", "teams", "join", "call", "zoom", "meet"], run="join", plugin="Clock+"),
                     recordable=False),
                cmd("clock-refresh", "Refresh calendars", "Clock+", "󰑓",
                    ["omarchy-shell", "jvdp.clock", "refresh"], ["calendar", "refresh", "sync"], plugin="Clock+"),
            ]
        if installed("jvdp.weather"):
            out.append(cmd("weather", "Weather", "Weather+ · forecast", "󰖐",
                           ["omarchy-shell", "shell", "toggle", "jvdp.weather"], ["weather", "forecast", "rain"],
                           plugin="Weather+"))
        if installed("jvdp.meetings") and os.path.exists(util.HOME / ".local/bin/meetings"):
            out.append(cmd("meetings", "Start or stop meeting notes", "Omarchy Meetings · transcribe a meeting", "󰍬",
                           [str(util.HOME / ".local/bin/meetings")], ["meeting", "record", "transcribe", "notes"],
                           plugin="Meetings"))
        return out

    def search(self, q, scoped):
        found = self.rank(q, self._commands())
        # "awake 2h": the command that takes a duration, filled in. An id of its own:
        # the filled-in copy must never stand in for the plain command in history.
        head, _, rest = q.strip().partition(" ")
        if rest and head.lower() == "awake" and installed("jvdp.awake"):
            found.append(dict(cmd("awake-for:filled", f"Stay awake for {rest}", "Awake", "󰅶", None, run="awake-for",
                                  plugin="Awake"), score=960, _filled=rest, recordable=False))
        if rest and head.lower() == "block" and installed("jvdp.netwatch") \
                and os.path.exists("/usr/local/lib/omarchy-netwatch/netwatch-block"):
            found.append(dict(cmd("nw-block:filled", f"Block {rest}", "Netwatch", "󰒃", None, run="nw-block",
                                  plugin="Netwatch"), score=960, _filled=rest, recordable=False))
        return found

    def browse(self):
        return self._commands()

    def resolve(self, item_id):
        for it in self._commands():
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        if it.get("_run") == "join":
            return [action("default", "Review meeting", "󰤙")]
        return [action("default", "Run", "󰘳")]

    def run(self, it, aid, arg):
        if aid not in ("default", "join") or (aid == "join" and it.get("_run") != "agenda"):
            return []
        if it.get("_filled"):
            arg = it["_filled"]
        # "join" also comes from the agenda page's action.
        what = "join" if aid == "join" else it.get("_run")
        if what == "snag-url":
            if not isinstance(arg, str) or not util.is_http_url(arg.strip()) or not installed("jvdp.snag"):
                return [toast("That isn't a link", True)]
            util.spawn([_bin("jvdp.snag", "snag"), arg.strip()])
        elif what == "awake-for":
            dur = arg.strip() if isinstance(arg, str) else ""
            if not re.fullmatch(r"\+?\d+[mh]?|on|off", dur):
                return [toast("Use a duration like 90m or 2h", True)]
            util.spawn([_bin("jvdp.awake", "omarchy-awake"), dur])
        elif what in ("nw-block", "nw-unblock"):
            domain = arg.strip() if isinstance(arg, str) else ""
            domain = domain.lower().removeprefix("https://").removeprefix("http://").split("/")[0]
            if not DOMAIN.fullmatch(domain):
                return [toast("That isn't a domain name", True)]
            if not installed("jvdp.netwatch") or not os.path.isfile("/usr/local/lib/omarchy-netwatch/netwatch-block"):
                return [toast("The Netwatch helper is no longer available", True)]
            util.spawn(["pkexec", "/usr/local/lib/omarchy-netwatch/netwatch-block",
                        "block" if what == "nw-block" else "unblock", domain])
        elif what == "agenda":
            return [detail("Today's agenda", agenda_text(), icon="󰃭",
                           actions=[action("join", "Review next meeting", "󰤙", "ctrl+j")])]
        elif what == "join":
            return self._review_meeting(from_agenda=aid == "join")
        else:
            util.spawn(it["_argv"])
        return [close()]

    def _review_meeting(self, *, from_agenda):
        with self._meeting_lock:
            epoch = self._meeting_epoch
        event = min(upcoming_meetings(), key=lambda e: e["start"], default=None)
        if event is None:
            return [toast("No meeting with a usable link coming up", True)]
        token = secrets.token_urlsafe(24)
        with self._meeting_lock:
            if epoch != self._meeting_epoch:
                return []
            now = time.monotonic()
            self._meetings = {key: value for key, value in self._meetings.items() if value[1] > now}
            if len(self._meetings) >= 16:
                self._meetings.pop(next(iter(self._meetings)))
            self._meetings[token] = (meeting_reference(event), now + 120)
        title = " ".join(str(event.get("title") or "(untitled)").split())[:160]
        when = datetime.datetime.fromtimestamp(event["start"]).strftime("%a %d %b, %H:%M")
        step = form("confirm-meeting:" + token, "Review meeting link", [
            {"type": "info", "label": "Meeting: " + title, "hint": when},
            {"type": "info", "label": "Opens: " + meeting_host(event["url"])},
        ], submit="Open meeting link", icon="󰤙")
        if from_agenda:
            step["form"]["backToDetail"] = True
        return [step]

    def submit(self, form_id, values):
        token = form_id.partition(":")[2]
        with self._meeting_lock:
            pending = self._meetings.pop(token, None)
        if pending is None or pending[1] <= time.monotonic() or not installed("jvdp.clock"):
            return [toast("Meeting preview expired; open it again", True)]
        reference, _ = pending
        if not any(meeting_reference(e) == reference for e in upcoming_meetings()):
            return [toast("That meeting or its link changed; review it again", True)]
        util.open_target(reference[-1])
        return [close()]


def _events() -> list[dict]:
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "omarchy-clock/events.json")
    try:
        data = json.loads(util.read_bounded(path, limit=4_000_000))
    except (OSError, ValueError, RecursionError):
        return []
    rows = data.get("events") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows[:5000]:
        if not isinstance(row, dict) or row.get("declined"):
            continue
        start, end = row.get("start"), row.get("end")
        # Leave room for local UTC offsets near datetime's supported extremes.
        times = all(type(t) in (int, float) and -62_100_000_000 < t < 253_370_000_000 and math.isfinite(t)
                    for t in (start, end))
        if not times and not row.get("all_day"):
            continue
        out.append(dict(row, start=start if times else 0, end=end if times else 0))
    return out


def agenda_text() -> str:
    today = datetime.date.today().isoformat()
    rows = []
    for e in sorted(_events(), key=lambda e: e.get("start", 0)):
        if e.get("date") != today:
            continue
        if e.get("all_day"):
            when = "all day"
        else:
            s = datetime.datetime.fromtimestamp(e["start"]).strftime("%H:%M")
            t = datetime.datetime.fromtimestamp(e["end"]).strftime("%H:%M")
            when = f"{s}–{t}"
        line = f"{when:>13}  {str(e.get('title') or '(no title)')[:256]}"
        extra = " · ".join(str(x)[:256] for x in (e.get("calendar"), e.get("location")) if x)
        if extra:
            line += f"\n{'':>13}  {extra}"
        rows.append(line)
    if not rows:
        return "Nothing on the calendar today."
    return "\n".join(rows)


def meeting_reference(event):
    return (event.get("id"), event["start"], event["end"], event.get("title"), event.get("calendar"), event["url"])


def meeting_host(url):
    if not util.is_http_url(url):
        return ""
    parsed = urllib.parse.urlsplit(url)
    if not re.fullmatch(r"[a-zA-Z0-9.:\[\]-]+", parsed.netloc):
        return ""
    if "[" in parsed.netloc and not re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parsed.netloc):
        return ""
    host = parsed.hostname.rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Browsers interpret numeric final labels as IPv4, including forms
        # such as abbreviated, hexadecimal and octal addresses.
        last = host.rsplit(".", 1)[-1]
        if (len(host) > 253 or not re.fullmatch(r"[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})*\.?", parsed.hostname)
                or re.fullmatch(r"[0-9]+|0x[0-9a-f]*", last, flags=re.I)):
            return ""
        host = parsed.hostname
    else:
        host = f"[{address.compressed}]" if address.version == 6 else str(address)
    return host + (f":{parsed.port}" if parsed.port is not None else "")


def upcoming_meetings() -> list[dict]:
    now = datetime.datetime.now().timestamp()
    return [event for event in _events() if not event.get("all_day") and event["end"] > now
            and event["start"] < now + 12 * 3600 and meeting_host(event.get("url"))]
