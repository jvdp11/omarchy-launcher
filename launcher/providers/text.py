"""Text you put somewhere: clipboard history, emoji and snippets."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from . import Provider, action, close, entry_index, form, item, paste_after_close, refresh, set_query, stable_entries, toast
from .. import match, util
from ..clipboard_offer import snippet_clipboard

CLIP_HISTORY = util.HOME / ".local/state/omarchy/clipboard-history.json"
CLIP_IMAGE_DIR = util.STATE.parent / "omarchy/clipboard-images"
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp", "image/tiff"}
EMOJI_JSON = os.path.join(util.OMARCHY_PATH, "shell/plugins/emojis/emojis.json")


def _clipboard_image(path, mime):
    if not isinstance(path, str) or not os.path.isabs(path) or not isinstance(mime, str) or mime not in IMAGE_MIMES:
        return None
    try:
        p = Path(path).resolve(strict=True)
        if not p.is_relative_to(CLIP_IMAGE_DIR.resolve()) or not p.is_file():
            return None
        st = p.stat()
    except (OSError, RuntimeError, ValueError):
        return None
    return str(p), (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _copy_image(it, paste=False):
    if _clipboard_image(it["_path"], it["_mime"]) != (it["_path"], it["_identity"]):
        raise util.ActionUnavailable("That clipboard image is gone")
    if paste and not util.have("wtype"):
        raise util.ActionUnavailable("Pasting requires wtype")
    try:
        fd = os.open(it["_path"], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as image:
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) != it["_identity"]:
                raise util.ActionUnavailable("That clipboard image is gone")
            subprocess.run(["wl-copy", "--type", it["_mime"]], stdin=image, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=3, start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        raise util.ActionUnavailable("Could not copy the clipboard image") from None


class Clipboard(Provider):
    """Omarchy's clipboard history (the Super+Ctrl+V manager), searchable here."""

    id = "clipboard"
    name = "Clipboard history"
    prefix = "cb"
    in_global = False

    def _entries(self) -> list[dict]:
        try:
            data = json.loads(util.read_bounded(CLIP_HISTORY, limit=16 * 1024 * 1024))
        except (OSError, ValueError, RecursionError):
            return []
        out = []
        for e in data if isinstance(data, list) else []:
            if not isinstance(e, dict):
                continue
            if e.get("type") == "text" and isinstance(e.get("text"), str):
                text = e["text"]
                one_line = " ".join(text.split())
                lines = text.count("\n") + 1
                out.append(item("clipboard", hashlib.sha256(text.encode(errors="surrogatepass")).hexdigest(), one_line[:200] or "(blank)",
                                subtitle=f"{lines} lines · {len(text)} characters" if lines > 1 else f"{len(text)} characters",
                                icon="󰅍", accessory="Clipboard", recordable=False, _text=text))
            elif e.get("type") == "image":
                mime = e.get("mime") or "image/png"
                image = _clipboard_image(e.get("path"), mime)
                if image is None:
                    continue
                path, identity = image
                key = hashlib.sha256(os.fsencode(path)).hexdigest()
                out.append(item("clipboard", "image:" + key, os.path.basename(path),
                                subtitle=mime, image=path, icon="󰋩", accessory="Clipboard",
                                recordable=False, _path=path, _mime=mime, _identity=identity))
        return out

    def search(self, q, scoped):
        entries = self._entries()
        if not q.strip():
            return [dict(e, score=500 - i) for i, e in enumerate(entries[:100])]
        out = []
        ql = match.fold(q)
        for i, e in enumerate(entries):
            hay = match.fold(e.get("_text") or e["title"])
            if ql in hay:
                out.append(dict(e, score=700 - min(i, 300)))
            elif len(out) < 50:
                s = match.score_text(q, e["title"][:120])
                if s >= 400:
                    out.append(dict(e, score=s - 200 - min(i, 100)))
        return out

    def browse(self):
        return self.search("", True)

    def actions(self, it):
        acts = [action("default", "Paste", "󰆒"), action("copy", "Copy", "󰆏", "ctrl+c")]
        if it.get("_text"):
            acts.append(action("show", "Show full text", "󰈙", "ctrl+enter"))
        acts.append(action("manager", "Open clipboard manager", "󰅌", "ctrl+m"))
        return acts

    def run(self, it, aid, arg):
        if aid == "manager":
            util.spawn(["omarchy-shell", "shell", "summon", "omarchy.clipboard"])
            return [close()]
        if aid == "show":
            from . import detail
            return [detail("Clipboard", it.get("_text", ""), icon="󰅍",
                           actions=[action("copy", "Copy", "󰆏", "ctrl+c")])]
        if aid not in ("copy", "default"):
            return []
        if it.get("_path"):
            if _clipboard_image(it["_path"], it["_mime"]) != (it["_path"], it["_identity"]):
                return [toast("That clipboard image is gone", True), refresh()]
            if aid == "copy":
                _copy_image(it)
                return [close()]
            return [paste_after_close(_copy_image, it, True)]
        # Use the selected snapshot: clipboard history may reorder meanwhile.
        if aid == "copy":
            util.copy(it["_text"])
            return [close()]
        return [paste_after_close(util.prepare_paste, it["_text"])]


class Emoji(Provider):
    id = "emoji"
    name = "Emoji"
    prefix = ":"
    in_global = False

    def __init__(self, ctx):
        super().__init__(ctx)
        self._emojis = None

    def _load(self):
        if self._emojis is None:
            try:
                with open(EMOJI_JSON, encoding="utf-8") as f:
                    data = json.load(f)
                self._emojis = [(e["e"], e.get("k", "")) for e in data if isinstance(e, dict) and e.get("e")]
            except (OSError, ValueError, KeyError):
                self._emojis = []
        return self._emojis

    def _item(self, e, k, score):
        name = k.split("  ")[0]
        words = k.split()
        # Omarchy's keyword list starts with the emoji's name; keep it short.
        title = " ".join(words[:5]) if words else e
        return item("emoji", e, title, icon=e, accessory="Emoji", recordable=True, score=score,
                    subtitle="", _emoji=e, _keywords=[name])

    def search(self, q, scoped):
        q = q.strip()
        out = []
        for i, (e, k) in enumerate(self._load()):
            if not q:
                if i < 80:
                    out.append(self._item(e, k, 500 - i))
                continue
            s = max((match.score_text(q, w) for w in k.split()), default=0)
            if s >= 600:
                out.append(self._item(e, k, s - i // 50))
            if len(out) >= 120:
                break
        return out

    def browse(self):
        return self.search("", True)

    def resolve(self, item_id):
        e = item_id.split(":", 1)[1]
        for em, k in self._load():
            if em == e:
                return self._item(em, k, 0)
        return None

    def actions(self, it):
        return [action("default", "Insert", "󰆒"), action("copy", "Copy", "󰆏", "ctrl+c")]

    def run(self, it, aid, arg):
        if aid == "copy":
            util.copy(it["_emoji"])
            return [close()]
        return [paste_after_close(util.prepare_paste, it["_emoji"], True)]


def expand_snippet(text: str, clipboard: str | None = None) -> str:
    """Fill in {date}, {time}, {datetime}, {weekday}, {uuid} and {clipboard}."""
    now = datetime.datetime.now()
    values = {
        "date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"), "weekday": now.strftime("%A"),
        "uuid": str(uuid.uuid4()),
    }

    if "{clipboard}" in text:
        values["clipboard"] = clipboard if clipboard is not None else snippet_clipboard()
        if len(text) + text.count("{clipboard}") * (len(values["clipboard"]) - len("{clipboard}")) > util.MAX_OUTPUT:
            raise util.ActionUnavailable("The expanded snippet is too large")
    return re.sub(r"\{(date|time|datetime|weekday|uuid|clipboard)\}", lambda m: values[m[1]], text)


class Snippets(Provider):
    id = "snippets"
    name = "Snippets"
    prefix = "sn"
    description = "Saved text; {date} {time} {clipboard} {uuid} are filled in"

    def _items(self):
        out = [item("snippets", "new", "Create snippet", subtitle="Save text to paste with a few keys",
                    icon="󰐕", accessory="Snippet", recordable=False, _new=True)]
        for sn in stable_entries(self.settings, "snippets", "snippets", lambda e: str(e.get("name") or str(e.get("text", ""))[:40])):
            if not isinstance(sn, dict) or not isinstance(sn.get("text"), str) or not sn["text"]:
                continue
            name = str(sn.get("name") or sn["text"][:40])
            kw = str(sn.get("keyword") or "")
            preview = " ".join(str(sn["text"]).split())[:120]
            out.append(item("snippets", sn["id"], name, subtitle=preview, icon="󰅪",
                            accessory=kw or "Snippet", _keywords=[kw] if kw else [], _eid=sn["id"],
                            _text=str(sn["text"]), _kw=kw))
        return out

    def search(self, q, scoped):
        items = self._items()
        ql = q.strip().lower()
        out = []
        for it in self.rank(q, items[1:]):
            if it.get("_kw") and it["_kw"].lower() == ql:
                it["score"] = 980
            out.append(it)
        if scoped:
            out += [dict(items[0], score=300)]
        return out

    def browse(self):
        return self._items()

    def resolve(self, item_id):
        for it in self._items():
            if it["id"] == item_id:
                return it
        return None

    def actions(self, it):
        if it.get("_new"):
            return [action("default", "Create snippet", "󰐕")]
        return [action("default", "Paste", "󰆒"), action("copy", "Copy", "󰆏", "ctrl+c"),
                action("edit", "Edit snippet", "󰏫", "ctrl+e"), action("delete", "Delete snippet", "󰆴", "ctrl+d")]

    def run(self, it, aid, arg):
        if it.get("_new") or aid == "edit":
            snippets = self.settings.get("snippets", [])
            n = -1 if it.get("_new") else entry_index(snippets, it.get("_eid", ""))
            if not it.get("_new") and n < 0:
                return [toast("That snippet is gone", True), refresh()]
            sn = {} if it.get("_new") else snippets[n]
            return [form(f"snippet:{'new' if it.get('_new') else it['_eid']}",
                         "Create snippet" if it.get("_new") else "Edit snippet", [
                             {"key": "name", "label": "Name", "type": "text", "value": sn.get("name", "")},
                             {"key": "keyword", "label": "Keyword", "type": "text", "value": sn.get("keyword", ""),
                              "hint": "Type it in the launcher to find this snippet first"},
                             {"key": "text", "label": "Text", "type": "textarea", "value": sn.get("text", ""),
                              "hint": "{date} {time} {datetime} {weekday} {uuid} {clipboard} are filled in"},
                         ], icon="󰅪")]
        if aid == "delete":
            snippets = list(self.settings.get("snippets", []))
            n = entry_index(snippets, it.get("_eid", ""))
            if n < 0:
                return [toast("That snippet is gone", True), refresh()]
            snippets.pop(n)
            self.settings.set_many({"snippets": snippets})
            return [toast("Deleted " + it["title"]), refresh()]
        # The snippet as it is now, not a remembered copy of it.
        current = self.settings.get("snippets", [])
        n = entry_index(current, it.get("_eid", ""))
        if n < 0:
            return [toast("That snippet is gone", True), refresh()]
        text = expand_snippet(str(current[n].get("text", "")))
        if aid == "copy":
            util.copy(text)
            return [toast("Copied"), close()]
        return [paste_after_close(util.prepare_paste, text)]

    def submit(self, form_id, values):
        which = form_id.split(":", 1)[1]
        text = str(values.get("text") or "")
        if not text.strip():
            return [toast("A snippet needs some text", True)]
        entry = {"name": str(values.get("name") or "").strip() or text.strip().splitlines()[0][:40],
                 "keyword": str(values.get("keyword") or "").strip(), "text": text}
        snippets = list(self.settings.get("snippets", []))
        if which == "new":
            snippets.append(dict(entry, id=uuid.uuid4().hex[:12]))
        else:
            n = entry_index(snippets, which)
            if n < 0:
                return [toast("That snippet is gone", True)]
            snippets[n] = dict(entry, id=which)
        self.settings.set_many({"snippets": snippets})
        return [toast("Saved " + entry["name"]), set_query(self.browse_query())]
