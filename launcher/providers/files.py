"""Files and folders: recently used ones in the normal search, everything under
the configured folders behind `/` (searched with fd)."""

from __future__ import annotations

import os
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from . import Provider, action, close, item, toast
from .. import match, util

RECENT_XBEL = util.HOME / ".local/share/recently-used.xbel"

ICONS = {
    "dir": "󰉋", "image": "󰈟", "video": "󰈫", "audio": "󰈣", "pdf": "󰈦", "archive": "󰗄",
    "code": "󰈮", "text": "󰈙", "sheet": "󰈛", "doc": "󰈬", "slides": "󰈧", "file": "󰈔",
}
EXT_KIND = {}
for kind, exts in {
    "image": "png jpg jpeg gif webp svg heic avif bmp tiff",
    "video": "mp4 mkv webm mov avi m4v",
    "audio": "mp3 flac ogg opus wav m4a aac",
    "pdf": "pdf",
    "archive": "zip tar gz xz zst 7z rar bz2 tgz",
    "code": "py js ts tsx jsx qml rs go c h cpp sh bash lua json toml yaml yml rb java kt swift html css",
    "text": "txt md org log csv conf ini",
    "sheet": "xlsx xls ods",
    "doc": "docx doc odt rtf",
    "slides": "pptx ppt odp key",
}.items():
    for ext in exts.split():
        EXT_KIND[ext] = kind


def icon_for(path: str, is_dir: bool = False) -> str:
    if is_dir:
        return ICONS["dir"]
    ext = path.rsplit(".", 1)[-1].lower() if "." in os.path.basename(path) else ""
    return ICONS.get(EXT_KIND.get(ext, "file"), ICONS["file"])


def _raw_name(path: str) -> bool:
    return any("\udc80" <= char <= "\udcff" for char in path)


def _display_path(path: str) -> str:
    return os.fsencode(path).decode("utf-8", "backslashreplace") if _raw_name(path) else path


def _open_file(path: str) -> None:
    if _raw_name(path):
        if not util.have("gio"):
            raise util.ActionUnavailable("Opening this filename requires gio")
        # Omarchy's app-launch transport expects UTF-8. GIO can decode the
        # ASCII file URI back into the original path bytes on the other side.
        util.app(["gio", "open", Path(path).as_uri()])
    else:
        util.open_target(path)


def recent_files(limit: int = 60) -> list[str]:
    try:
        root = ET.fromstring(util.read_bounded(RECENT_XBEL))
    except (OSError, ValueError, ET.ParseError):
        return []
    rows = []
    for bm in root.iter("bookmark"):
        try:
            url = urllib.parse.urlsplit(bm.get("href", ""))
        except ValueError:
            continue
        if url.scheme != "file" or url.netloc not in ("", "localhost") or not url.path.startswith("/"):
            continue
        path = os.fsdecode(urllib.parse.unquote_to_bytes(url.path))
        if "\x00" in path:
            continue
        rows.append((bm.get("visited") or bm.get("modified") or "", path))
    rows.sort(reverse=True)
    seen = []
    for _, p in rows:
        if p not in seen and os.path.exists(p):
            seen.append(p)
        if len(seen) >= limit:
            break
    return seen


class Files(Provider):
    id = "files"
    name = "Files"
    prefix = "/"
    in_global = True     # recent files only; the full search needs the prefix
    slow = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.recent: list[str] = []

    def refresh(self):
        if self.settings.get("files.recent"):
            self.recent = recent_files()
        else:
            self.recent = []

    def _item(self, path: str, score: int = 0, recent: bool = False) -> dict:
        is_dir = os.path.isdir(path)
        name = os.path.basename(path.rstrip("/")) or path
        raw = _raw_name(path)
        label = "Recent file" if recent else ("Folder" if is_dir else "File")
        # QML/JSON cannot round-trip arbitrary filesystem bytes as a string id.
        return item("files", Path(path).as_uri() if raw else path, _display_path(name),
                    subtitle=_display_path(util.tilde(os.path.dirname(path))),
                    icon=icon_for(path, is_dir), accessory=label + (" · non-UTF-8 path" if raw else ""),
                    recordable=False, score=score, _path=path, _dir=is_dir)

    def search(self, q, scoped):
        q = q.strip()
        out = []
        if self.settings.get("files.recent"):
            for p in self.recent:
                s = match.score(q, os.path.basename(p)) if q else 500
                if s >= (600 if not scoped else 300):
                    out.append(self._item(p, s - (100 if not scoped else 0), recent=True))
        if scoped and len(q) >= 2:
            # Typing quickly fires a search per key; wait a moment, and skip
            # this one if a newer search has started meanwhile.
            seq = self.ctx.current_seq
            time.sleep(0.12)
            if self.ctx.current_seq != seq:
                return []
            have = {it["_path"] for it in out}
            for p in self._fd(q):
                if p not in have:
                    s = match.score(q, os.path.basename(p.rstrip("/")))
                    out.append(self._item(p.rstrip("/"), s or 100))
        return out

    def browse(self):
        if not self.settings.get("files.recent"):
            return []
        return [self._item(p, 500 - i, recent=True) for i, p in enumerate(self.recent[:30])]

    def resolve(self, item_id):
        # Older versions recorded files. Rebuild the row from its absolute id;
        # never accept a separately stored path or action from history.
        path = item_id.partition(":")[2]
        if path.startswith("file:///"):
            path = os.fsdecode(urllib.parse.unquote_to_bytes(path.removeprefix("file://")))
        if os.path.isabs(path) and os.path.exists(path):
            return self._item(path)
        return None

    def _fd(self, q: str) -> list[str]:
        if not util.have("fd"):
            return []
        roots = [str(util.expand(r)) for r in self.settings.get("files.roots", ["~"]) if util.expand(r).exists()]
        if not roots:
            return []
        argv = ["fd", "--absolute-path", "--print0", "--max-results", "150", "--color", "never",
                "--max-depth", str(int(self.settings.get("files.maxDepth", 8) or 8)), "--ignore-case"]
        if self.settings.get("files.hidden"):
            argv.append("--hidden")
        for ex in self.settings.get("files.exclude", []):
            argv += ["--exclude", str(ex)]
        # Every word must appear in the full path, the last one in the name.
        words = q.split()
        if len(words) > 1:
            argv.append("--full-path")
        # "--": a pattern that starts with "-" is a pattern, not an option (`/ -h`).
        argv += ["--", ".*".join(_regex_escape(w) for w in words) if len(words) > 1 else _regex_escape(q)]
        argv += roots
        try:
            code, out, _ = util.communicate(argv, timeout=3, max_output=1_000_000, filesystem_stdout=True)
        except (OSError, subprocess.SubprocessError):
            return []
        return [path for path in out.split("\0") if os.path.isabs(path)] if code == 0 else []

    def actions(self, it):
        path = it.get("_path", "")
        folder = path if it.get("_dir") else os.path.dirname(path)
        raw = _raw_name(path)
        acts = [action("default", "Open", "󰏌"), action("reveal", "Show in file manager", "󰉋", "ctrl+enter")]
        if not _raw_name(folder):
            acts.append(action("terminal", "Open terminal here", "󰆍", "ctrl+t"))
        if not raw:
            acts.append(action("editor", "Open in editor", "󰷈", "ctrl+e"))
        acts.append(action("copy-path", "Copy file URI" if raw else "Copy path", "󰆏", "ctrl+shift+c"))
        if not it.get("_dir"):
            acts.append(action("copy-file", "Copy file", "󰆏", "ctrl+c"))
        return acts

    def run(self, it, aid, arg):
        path = it["_path"]
        if not os.path.exists(path):
            return [toast("That file is gone", True)]
        folder = path if it.get("_dir") else os.path.dirname(path)
        if aid == "reveal":
            _open_file(folder)
        elif aid == "terminal":
            if _raw_name(folder):
                return [toast("Terminal launch needs a UTF-8 folder path", True)]
            util.terminal(cwd=folder)
        elif aid == "editor":
            if _raw_name(path):
                return [toast("Editor launch needs a UTF-8 path", True)]
            util.editor(path)
        elif aid == "copy-path":
            raw = _raw_name(path)
            util.copy(Path(path).as_uri() if raw else path)
            return [toast("Copied file URI" if raw else "Copied " + util.tilde(path))]
        elif aid == "copy-file":
            util.copy_files([path])
            return [toast("Copied the file")]
        else:
            _open_file(path)
        return [close()]


def _regex_escape(s: str) -> str:
    out = []
    for c in s:
        out.append("\\" + c if c in r".^$*+?()[]{}|\\" else c)
    return "".join(out)
