"""Settings: ~/.config/omarchy/omarchy-launcher.json.

The file holds only what differs from the defaults below, plus the lists the
user builds up (quicklinks, snippets, aliases, favourites). It is re-read
whenever it changes on disk, so editing it by hand works too.
"""

from __future__ import annotations

import copy
import json
import math
import os
import threading
from contextlib import contextmanager

from .state import PRIVATE
from .util import CONFIG, read_bounded, write_private_json

ENGINES = {
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q={query}"),
    "google": ("Google", "https://www.google.com/search?q={query}"),
    "kagi": ("Kagi", "https://kagi.com/search?q={query}"),
    "startpage": ("Startpage", "https://www.startpage.com/do/search?query={query}"),
    "bing": ("Bing", "https://www.bing.com/search?q={query}"),
    "custom": ("Custom", ""),
}

DEFAULT_QUICKLINKS = [
    {"name": "GitHub repository", "keyword": "gh", "url": "https://github.com/{query}"},
    {"name": "GitHub search", "keyword": "ghs", "url": "https://github.com/search?q={query}&type=repositories"},
    {"name": "Arch packages", "keyword": "pkg", "url": "https://archlinux.org/packages/?q={query}"},
    {"name": "AUR packages", "keyword": "aur", "url": "https://aur.archlinux.org/packages?K={query}"},
    {"name": "Arch Wiki", "keyword": "aw", "url": "https://wiki.archlinux.org/index.php?search={query}"},
    {"name": "YouTube", "keyword": "yt", "url": "https://www.youtube.com/results?search_query={query}"},
    {"name": "Wikipedia", "keyword": "wiki", "url": "https://en.wikipedia.org/w/index.php?search={query}"},
    {"name": "Google Maps", "keyword": "maps", "url": "https://www.google.com/maps/search/{query}"},
    {"name": "DeepL translate", "keyword": "tr", "url": "https://www.deepl.com/translator#auto/en/{query}"},
    {"name": "Omarchy manual", "keyword": "", "url": "https://learn.omacom.io/2/the-omarchy-manual"},
]

DEFAULTS = {
    "general": {
        "position": "top",          # top | center
        "width": 760,
        "rows": 9,                  # result rows visible before scrolling
        "home": "favourites-recent",  # favourites-recent | favourites | nothing
        "rememberQuery": False,     # reopen with the last search
        "fallbacks": ["web", "claude", "files"],  # rows under every search
        "showSubtitles": True,
    },
    # Per source: on/off, part of the normal search or only behind its prefix.
    # Filled in from the providers' own defaults (see Registry.source_defaults).
    "sources": {},
    "web": {"engine": "duckduckgo", "custom": ""},
    "files": {
        "roots": ["~"],
        "exclude": ["node_modules", ".git", ".cache", "__pycache__", ".venv", "venv", "target",
                    ".local/share/Trash", ".mozilla", ".zen", ".npm", ".cargo", ".rustup", "go/pkg"],
        "hidden": False,
        "maxDepth": 8,
        "recent": True,             # recently used files in the normal search
    },
    "calculator": {"currency": True},
    "shell": {"mode": "terminal"},  # terminal | background
    # Folder layout: globs for the project folders, the Markdown files `help`
    # searches, and the folder Claude answers from (its CLAUDE.md is the context).
    "projects": {"roots": ["~/Projects/*", "~/projects/*", "~/Work/*", "~/src/*", "~/code/*"],
                 "open": "terminal"},  # terminal | editor | files
    "manual": {"files": [(os.environ.get("DOTFILES") or "~/.dotfiles") + "/README.md"]},
    "onepassword": {"account": "", "clearAfter": 30, "primary": "password"},  # password | username | otp
    "claude": {"model": "sonnet", "folder": "~", "space": ""},  # space: herdr space for Ctrl+Enter
    "quicklinks": DEFAULT_QUICKLINKS,
    "snippets": [
        {"name": "Today's date", "keyword": "date", "text": "{date}"},
        {"name": "Shrug", "keyword": "shrug", "text": "¯\\_(ツ)_/¯"},
    ],
    "aliases": {},                  # "ff": "app:zen.desktop"
    "favourites": [],               # item ids, in order
}


def _merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = _merge(base[k], v) if k in base else v
        return out
    # A list or scalar from the file replaces the default as a whole, but only
    # when the type fits; a hand-edited "width": "wide" falls back.
    if base is None or over is None:
        return over if base is None else base
    if isinstance(base, bool) != isinstance(over, bool):
        return base
    if isinstance(base, (int, float)) and isinstance(over, (int, float)):
        return over if not isinstance(over, float) or math.isfinite(over) else base
    return over if type(over) is type(base) else base


def _clean(raw):
    if not isinstance(raw, dict):
        return {}
    def public_id(value):
        return isinstance(value, str) and ":" in value and not value.startswith(PRIVATE)
    if "favourites" in raw:
        fav = raw["favourites"]
        raw["favourites"] = list(dict.fromkeys(i for i in fav if public_id(i))) if isinstance(fav, list) else []
    if "aliases" in raw:
        aliases = raw["aliases"]
        raw["aliases"] = {k: v for k, v in aliases.items() if k and public_id(v)} if isinstance(aliases, dict) else {}
    for group, key in (("general", "fallbacks"), ("files", "roots"), ("files", "exclude"),
                       ("projects", "roots"), ("manual", "files")):
        options = raw.get(group)
        if isinstance(options, dict) and isinstance(options.get(key), list):
            options[key] = [v for v in options[key] if isinstance(v, str)]
    return raw


class Settings:
    def __init__(self, path=CONFIG, source_defaults: dict | None = None):
        self.path = path
        self.source_defaults = source_defaults or {}
        self._lock = threading.RLock()
        self._mtime = None
        self.raw: dict = {}
        self.data: dict = self.defaults()
        self.reload(force=True)

    def defaults(self) -> dict:
        d = copy.deepcopy(DEFAULTS)
        d["sources"] = copy.deepcopy(self.source_defaults)
        return d

    def _stamp(self):
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size

    def reload(self, force: bool = False, *, for_write: bool = False) -> None:
        with self._lock:
            try:
                stamp = self._stamp()
            except OSError:
                if for_write:
                    raise
                return
            if not force and stamp == self._mtime:
                return
            raw = {}
            if stamp is not None:
                try:
                    raw = json.loads(read_bounded(self.path), parse_constant=lambda _: None)
                    if not isinstance(raw, dict):
                        raise ValueError("Settings must be a JSON object")
                except (OSError, ValueError, RecursionError):
                    if for_write:
                        raise ValueError("Settings could not be read; the file was not changed") from None
                    return  # keep the last valid snapshot during an incomplete edit
            self._mtime = stamp
            self.raw = _clean(raw)
            self.data = _merge(self.defaults(), self.raw)

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def source(self, sid: str) -> dict:
        return self.get(f"sources.{sid}", {}) or {}

    @contextmanager
    def transaction(self):
        """Keep in-process read/modify/write operations on a single snapshot."""
        with self._lock:
            self.reload()
            yield

    def set_many(self, values: dict) -> None:
        """Set dotted keys and save. Values equal to the default are dropped."""
        self.update(lambda: values)

    def update(self, build) -> None:
        """Validate and build a change using the same snapshot used for saving."""
        with self._lock:
            self.reload(for_write=True)
            expected_stamp = self._mtime
            values = build()
            if not values:
                return
            raw = copy.deepcopy(self.raw)
            for dotted, value in values.items():
                node = raw
                parts = dotted.split(".")
                for part in parts[:-1]:
                    if not isinstance(node.get(part), dict):
                        node[part] = {}
                    node = node[part]
                node[parts[-1]] = value
            raw = _prune(_clean(raw), self.defaults())
            def check_snapshot():
                if self._stamp() != expected_stamp:
                    raise ValueError("Settings changed while you were saving. Reopen the form and try again.")
            self._write(raw, before_replace=check_snapshot)

    def _write(self, raw: dict, *, before_replace=None) -> None:
        write_private_json(self.path, raw, indent=2, before_replace=before_replace)
        self._mtime = object()
        self.raw = raw
        self.data = _merge(self.defaults(), raw)

    def reset(self) -> None:
        """Back to the defaults, keeping the user's lists."""
        with self._lock:
            self.reload(for_write=True)
            keep = {k: self.raw[k] for k in ("quicklinks", "snippets", "aliases", "favourites") if k in self.raw}
            self._write(keep)


def _prune(raw, defaults):
    """Drop values that equal their default, so the file stays small."""
    if not isinstance(raw, dict) or not isinstance(defaults, dict):
        return raw
    out = {}
    for k, v in raw.items():
        if k in defaults:
            if isinstance(v, dict) and isinstance(defaults[k], dict):
                pruned = _prune(v, defaults[k])
                if pruned:
                    out[k] = pruned
                continue
            if v == defaults[k]:
                continue
        out[k] = v
    return out
