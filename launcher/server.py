"""The backend the overlay talks to: one JSON object per line, both ways.

From the overlay:
  {"op": "apps", "apps": [...]}            the app list (from Omarchy's app library)
  {"op": "open"}                           the launcher opened: refresh what may have changed
  {"op": "query", "seq": 7, "q": "fire"}   search
  {"op": "actions", "seq": 8, "id": "…", "selection": "…"}   actions for the displayed row
  {"op": "run", "id": "…", "selection": "…", "action": "default", "arg": null}
  {"op": "submit", "form": "settings", "values": {...}}
  {"op": "paste", "token": "…"}             prepare a copy after dismissal
  {"op": "paste", "token": "…"}             overlay has dismissed and relinquished focus
  {"op": "copy", "text": "…"}              copy text the overlay shows (an answer, output)
  {"op": "stop"}                           cancel the current chat turn
  {"op": "chat", "turn": "1-0", "q": "…", "session": ""}   a question in the chat window

To the overlay:
  {"op": "results", "seq": 7, "items": [...], "done": false}   (again as slow sources finish)
  {"op": "actions", "seq": 8, "actions": [...]}
  {"op": "do", "steps": [...]}             what to do after a run or submit
  {"op": "paste-ready", "token": "…"}       copy succeeded; paste only if still dismissed
  {"op": "chat", "turn": "1-0", "text": "…", "status": "…", "session": "…", "done": true}
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
import time
import traceback
from contextlib import nullcontext

from . import util
from .providers import action, form, item, refresh, set_query, toast
from .providers.apps import Apps, Windows
from .providers.builtin import Builtin
from .providers.calc import Calculator
from .providers.files import Files
from .providers.knowledge import Claude, Manual
from .providers.omarchy import OmarchyMenu
from .providers.onepassword import OnePassword
from .providers.plugins import Plugins
from .providers.scripts import Scripts
from .providers.system import Azure, Devices, Keybindings, Processes, Shell, SystemInfo, Themes
from .providers.text import Clipboard, Emoji, Snippets
from .providers.web import Quicklinks, Web
from .providers.work import Herdr, Projects
from .providers.worldclock import WorldClock
from .settings import Settings
from .state import History

PROVIDERS = [Builtin, Apps, OmarchyMenu, Plugins, Scripts, Quicklinks, Snippets, Herdr, Projects, Windows,
             Calculator, WorldClock, SystemInfo, Files, Manual, Devices, Themes, OnePassword, Azure, Clipboard, Emoji,
             Web, Shell, Claude, Processes, Keybindings]

MAX_RESULTS = 80
MAX_QUERY = 4096
MAX_MESSAGE = 8 * 1024 * 1024  # larger than a normal complete desktop app inventory
GLOBAL_MIN = 300
COMMON_ACTIONS = ("fav", "unfav", "alias", "unalias", "forget")


def public(it: dict, favourites: list, aliases_for: dict) -> dict:
    out = {k: v for k, v in it.items() if not k.startswith("_")}
    out["fav"] = it["id"] in favourites
    if it["id"] in aliases_for and not out.get("accessory"):
        out["accessory"] = aliases_for[it["id"]]
    out.setdefault("arg", None)
    if "_selection" in it:
        out["selection"] = it["_selection"]
    return out


def _selection_data(row):
    return {k: v for k, v in row.items() if k not in ("_selection", "score", "section")}


class Server:
    def __init__(self, out=sys.stdout):
        self._out = out
        self._write_lock = threading.Lock()
        self.current_seq = 0
        self.current_q = ""
        self._list_guard = None
        self._query_generation = 0
        self._query_lock = threading.RLock()
        self.history = History()
        self.settings = Settings()
        self.providers = [cls(self) for cls in PROVIDERS]
        self.settings.source_defaults = {p.id: {"enabled": True, "global": p.in_global, "prefix": p.prefix}
                                         for p in self.providers}
        self.settings.reload(force=True)
        self.by_id = {p.id: p for p in self.providers}
        self.items: dict[str, dict] = {}      # only the current result page
        self._items_lock = threading.Lock()
        self._selection = 0
        self._selection_prefix = secrets.token_hex(8)
        self._refreshing = threading.Lock()
        self._worker_lock = threading.Lock()
        self._pending = {}  # provider -> newest waiting search, or None while busy
        self._pastes = {}   # short-lived, one-use actions; never send clipboard data to QML
        self._paste_epoch = 0
        self._paste_lock = threading.Lock()

    # Plumbing ---------------------------------------------------------------

    def emit(self, obj: dict) -> None:
        # ASCII escaping also carries names containing undecodable filesystem bytes.
        line = json.dumps(obj)
        with self._write_lock:
            self._out.write(line + "\n")
            self._out.flush()

    def prefix_of(self, p) -> str:
        return str(self.settings.source(p.id).get("prefix", p.prefix) or "")

    def enabled(self, p) -> bool:
        return bool(self.settings.source(p.id).get("enabled", True)) and p.available()

    def in_global(self, p) -> bool:
        return self.enabled(p) and bool(self.settings.source(p.id).get("global", p.in_global))

    def refresh_all(self, wait: bool = False) -> None:
        def work():
            if not self._refreshing.acquire(blocking=False):
                return
            try:
                threads = [threading.Thread(target=self._safe_refresh, args=(p,), daemon=True)
                           for p in self.providers if self.enabled(p)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            finally:
                self._refreshing.release()
            # Whatever is on screen may have changed (windows, menu conditions…).
            self.query(self.current_seq, self.current_q, rerun=True)

        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _safe_refresh(p) -> None:
        try:
            p.refresh()
        except Exception:
            traceback.print_exc(file=sys.stderr)

    def remember(self, items: list[dict]) -> list[dict]:
        tracked = []
        with self._items_lock:
            previous_page, self.items = self.items, {}
            for it in items:
                if it["id"] in self.items:
                    continue
                previous = previous_page.get(it["id"])
                if previous is not None and _selection_data(previous) == _selection_data(it):
                    token = previous["_selection"]
                else:
                    self._selection += 1
                    token = f"{self._selection_prefix}:{self._selection}"
                it = dict(it, _selection=token)
                self.items[it["id"]] = it
                tracked.append(it)
        return tracked

    def find(self, item_id: str, selection: str | None = None) -> dict | None:
        p = self.by_id.get(item_id.split(":", 1)[0])
        if not p or not self.enabled(p):
            return None
        try:
            if selection is None and p.id == "onepassword":
                # Legacy clients send the row id alone for both actions and
                # Enter. Use the same displayed primary field for both.
                with self._items_lock:
                    selection = self.items.get(item_id, {}).get("_selection")
            if selection is None:
                # Direct navigation (settings links, favourites, aliases) resolves
                # a stable id at its source, never a formerly displayed payload.
                return p.resolve(item_id)
            with self._items_lock:
                it = self.items.get(item_id)
            if not it or it.get("_selection") != selection:
                return None
            if p.id not in ("apps", "omarchy", "plugins", "quicklinks", "snippets", "onepassword",
                            "herdr", "devices", "azure", "themes", "projects", "manual") or it.get("_new") or it.get("_unlock"):
                return it
            filled = "_filled" in it
            current = p.resolve(item_id.removesuffix(":filled") if filled else item_id)
            def payload(row):
                return {k: v for k, v in row.items() if k.startswith("_") and k not in ("_selection", "_keywords", "_filled")
                        and not (p.id == "onepassword" and k == "_primary")}
            if not current or payload(it) != payload(current) or (not filled and it["title"] != current["title"]):
                return None
            return it
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return None

    # Searching --------------------------------------------------------------

    def scope(self, q: str):
        """(provider, rest) when the query starts with a provider's prefix."""
        low = q.lower()
        best = None
        for p in self.providers:
            if not self.enabled(p):
                continue
            prefix = self.prefix_of(p).lower()
            if not prefix:
                continue
            symbol = len(prefix) == 1 and not prefix.isalnum()
            if (symbol and low.startswith(prefix)) or low.startswith(prefix + " "):
                if best is None or len(prefix) > len(best[1]):
                    best = (p, prefix)
        scripts = self.by_id.get("scripts")
        if scripts and self.enabled(scripts):
            for prefix, script in scripts.list_prefixes().items():
                if low.startswith(prefix.lower() + " ") and (best is None or len(prefix) > len(best[1])):
                    best = (("script", script), prefix)
        if best is None:
            return None, q
        return best[0], q[len(best[1]):].lstrip()

    def query(self, seq: int, q: str, rerun: bool = False, list_guard=None) -> None:
        with self._query_lock:
            if rerun:
                seq, q = self.current_seq, self.current_q
                list_guard = self._list_guard
            elif seq < self.current_seq:
                return
            self.current_seq = seq
            self.current_q = q = q[:MAX_QUERY]
            self._list_guard = list_guard
            self._query_generation += 1
            generation = self._query_generation
            if not rerun:
                self._forget_pastes()
                with self._items_lock:
                    self.items = {}
                self.by_id["scripts"].leave_query()
                self.by_id["plugins"].leave_query()
        self.settings.reload()
        if not q.strip():
            self._emit_results(seq, generation, self.home(), done=True)
            return
        target, rest = self.scope(q)
        if list_guard is not None and (not isinstance(target, tuple) or Scripts.reference(target[1]) != list_guard):
            self._emit_results(seq, generation, [], done=True,
                               error="That list script or its prefix changed. Start a new search.")
            return
        if target is not None:
            self._scoped(seq, generation, target, rest, rerun)
            return
        self._global(seq, generation, q.strip(), rerun)

    def _search(self, p, q: str, scoped: bool) -> list[dict]:
        try:
            if scoped and not q.strip():
                found = p.browse() or p.search("", True)
                found = [dict(it, score=it.get("score", 0) or (len(found) - i)) for i, it in enumerate(found)]
            else:
                found = p.search(q, scoped)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return []
        return found

    def _scoped(self, seq: int, generation: int, target, rest: str, rerun: bool) -> None:
        def work():
            if generation != self._query_generation:
                return
            if isinstance(target, tuple):
                try:
                    found = self.by_id["scripts"].list_search(target[1], rest)
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                    found = []
            else:
                found = self._search(target, rest, True)
            if seq == self.current_seq:
                self._emit_results(seq, generation, self._rank(found, rest, keep_order=not rest.strip()), done=True)

        p = target if not isinstance(target, tuple) else None
        if p is not None and not p.slow:
            work()
        else:
            if not rerun:
                self._emit_results(seq, generation, [], done=False)
            self._schedule(p.id if p else "scripts", generation, work)

    def _schedule(self, key, generation, work):
        """One running search and at most one waiting search per slow source."""
        with self._worker_lock:
            if generation != self._query_generation:
                return
            if key in self._pending:
                self._pending[key] = (generation, work)
                return
            self._pending[key] = None

        def drain():
            job = generation, work
            while True:
                try:
                    if job[0] == self._query_generation:
                        job[1]()
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                with self._worker_lock:
                    job = self._pending.pop(key)
                    if job is None:
                        return
                    self._pending[key] = None

        threading.Thread(target=drain, daemon=True).start()

    def _global(self, seq: int, generation: int, q: str, rerun: bool) -> None:
        fast, slow = [], []
        for p in self.providers:
            if self.in_global(p):
                (slow if p.slow else fast).append(p)
        found: list[dict] = []
        for p in fast:
            found += self._search(p, q, False)
        # Loose matches (letters scattered through a long title) only clutter
        # the normal search; behind a prefix they stay.
        found = [it for it in found if it.get("score", 0) >= GLOBAL_MIN]
        state = {"found": found, "pending": len(slow)}
        lock = threading.Lock()
        # A background refresh replaces the displayed page atomically. Its
        # partial pages don't establish that a previous slow result is gone.
        if not rerun or not slow:
            self._emit_results(seq, generation, self._rank(found, q, global_search=True) + self.fallbacks(q), done=not slow)

        def work(p):
            more = [it for it in self._search(p, q, False) if it.get("score", 0) >= GLOBAL_MIN]
            with lock:
                state["found"] = state["found"] + more
                state["pending"] -= 1
                done = state["pending"] == 0
                if seq == self.current_seq and (done or (more and not rerun)):
                    self._emit_results(seq, generation, self._rank(state["found"], q, global_search=True) + self.fallbacks(q), done=done)

        for p in slow:
            self._schedule(p.id, generation, lambda p=p: work(p))

    def _rank(self, found: list[dict], q: str, keep_order: bool = False, global_search=False) -> list[dict]:
        favourites = self.settings.get("favourites", [])
        aliases = {a.lower(): i for a, i in self.settings.get("aliases", {}).items()}
        ql = q.strip().lower()
        seen = set()
        ranked = []
        for it in found:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            s = float(it.get("score", 0))
            if not keep_order:
                if it.get("recordable", True):
                    s += self.history.boost(it["id"], ql)
                if it["id"] in favourites:
                    s += 80
            if aliases.get(ql) == it["id"]:
                s += 5000
            it = dict(it, score=s)
            ranked.append(it)
        # An alias typed exactly brings its item even when no source matched it.
        if global_search and ql in aliases and aliases[ql] not in seen:
            hit = self.find(aliases[ql])
            if hit:
                ranked.append(dict(hit, score=6000))
        ranked.sort(key=lambda it: -it["score"])
        return ranked[:MAX_RESULTS]

    def fallbacks(self, q: str) -> list[dict]:
        out = self._fallbacks(q)
        for it in out:
            it["score"] = 0
        return out

    def _fallbacks(self, q: str) -> list[dict]:
        out = []
        for key in self.settings.get("general.fallbacks", []):
            if key == "web" and self.enabled(self.by_id["web"]):
                out.append(dict(self.by_id["web"].fallback(q), section="fallback"))
            elif key == "claude" and self.enabled(self.by_id["claude"]):
                out.append(dict(self.by_id["claude"].fallback(q), section="fallback"))
            elif key == "files" and self.enabled(self.by_id["files"]):
                prefix = self.prefix_of(self.by_id["files"]) or "/"
                out.append(item("launcher", "find-files", f"Search files for “{q}”", icon="󰈞",
                                accessory="Files", recordable=False, section="fallback",
                                _query=prefix + ("" if len(prefix) == 1 and not prefix.isalnum() else " ") + q))
        return out

    def home(self) -> list[dict]:
        mode = self.settings.get("general.home", "favourites-recent")
        if mode == "nothing":
            return []
        out = []
        favs = self.settings.get("favourites", [])
        for fid in favs:
            it = self.find(fid)
            if it:
                out.append(dict(it, section="Favourites", score=0))
        if mode == "favourites-recent":
            shown = set(favs)
            recent = 0
            for snap in self.history.recent(None):
                if snap.get("id") in shown:
                    continue
                current = self.find(snap["id"])
                if current is None:
                    continue
                shown.add(snap["id"])
                out.append(dict(current, section="Recent", score=0))
                recent += 1
                if recent >= 8:
                    break
        # Fill the rest of the screen, so it never opens empty: the dock's
        # pinned apps, then a few things worth knowing the launcher does.
        rows = max(4, min(20, int(self.settings.get("general.rows", 9) or 9)))
        if len(out) < rows + 3:
            shown = {o["id"] for o in out}
            for sid in self.suggestions():
                if len(out) >= rows + 3:
                    break
                if sid in shown:
                    continue
                it = self.find(sid)
                if it:
                    shown.add(sid)
                    out.append(dict(it, section="Suggested", score=0))
        return out

    def suggestions(self) -> list[str]:
        ids = []
        try:
            data = json.loads(util.read_bounded(util.HOME / ".config/omarchy/shell.json"))
            pinned = (data.get("dock") or {}).get("pinned") or []
        except (OSError, ValueError, AttributeError, RecursionError):
            pinned = []
        if isinstance(pinned, list):
            ids += ["apps:" + p for p in pinned if isinstance(p, str)]
        ids += ["plugins:agenda", "launcher:mode:clipboard", "launcher:mode:files", "launcher:mode:claude",
                "launcher:mode:onepassword", "launcher:mode:emoji", "launcher:settings"]
        return ids

    def _emit_results(self, seq: int, generation: int, items: list[dict], done: bool, error=None) -> None:
        with self._query_lock:
            if generation != self._query_generation:
                return
            items = self.remember(items)
            favs = self.settings.get("favourites", [])
            aliases_for = {v: k for k, v in self.settings.get("aliases", {}).items()}
            msg = {"op": "results", "seq": seq, "items": [public(it, favs, aliases_for) for it in items], "done": done}
            if error:
                msg["error"] = error
            self.emit(msg)

    # Acting -----------------------------------------------------------------

    def actions(self, seq: int, item_id: str, selection: str | None = None) -> None:
        it = self.find(item_id, selection)
        acts = []
        if it:
            p = self.by_id.get(item_id.split(":", 1)[0])
            try:
                acts = list(p.actions(it)) if p else []
            except Exception:
                traceback.print_exc(file=sys.stderr)
            if it.get("recordable", True) and not item_id.startswith("launcher:find-files"):
                fav = item_id in self.settings.get("favourites", [])
                acts.append(action("unfav" if fav else "fav", "Remove from favourites" if fav else "Add to favourites",
                                   "󰓒", "ctrl+p"))
                aliases = [a for a, i in self.settings.get("aliases", {}).items() if i == item_id]
                acts.append(action("alias", f"Change alias ({aliases[0]})" if aliases else "Set alias…", "󰌌", "ctrl+l"))
                if aliases:
                    acts.append(action("unalias", "Remove alias", "󰌍"))
                if item_id in self.history.entries:
                    acts.append(action("forget", "Remove from recent", "󰆴"))
        self.emit({"op": "actions", "seq": seq, "id": item_id, "selection": selection,
                   "actions": [{k: v for k, v in a.items() if not k.startswith("_")} for a in acts]})

    def run(self, item_id: str, aid: str, arg, selection: str | None = None, request=None, prompt=None) -> None:
        aid = aid or "default"
        with self._query_lock:
            paste_epoch = self._paste_epoch
            used_query = self.current_q.strip().lower()
        self.settings.reload()
        it = self.find(item_id, selection)
        if not it:
            self.emit({"op": "do", "request": request, "steps": [toast("That result is gone", True), refresh()]})
            return
        try:
            steps = self._run(it, aid, arg, used_query, prompt)
        except util.ActionUnavailable as e:
            steps = [toast(str(e), True)]
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            steps = [toast(f"Something went wrong: {e}", True)]
        public_steps = []
        for st in steps:
            if st.get("type") == "paste":
                token = self._queue_paste(st["_perform"], it, used_query, paste_epoch)
                if token:
                    public_steps.append({"type": "paste", "token": token})
                continue
            if st.get("type") in ("arg", "detail"):
                st.setdefault("item", item_id)
                st["selection"] = selection
            public_steps.append(st)
        self.emit({"op": "do", "request": request, "steps": public_steps})

    def _run(self, it: dict, aid: str, arg, used_query: str = "", prompt=None) -> list[dict]:
        item_id = it["id"]
        if aid in COMMON_ACTIONS:
            with self.settings.transaction():
                return self._common(it, aid, arg) if it.get("recordable", True) else []
        if item_id == "launcher:find-files":
            return [set_query(it["_query"])]
        # An item that takes an argument asks for it first.
        if it.get("arg") and arg is None and aid == "default" and not item_id.startswith("scripts:"):
            return [{"type": "arg", "item": item_id, "action": aid, "title": it["title"],
                     "placeholder": it["arg"].get("placeholder", "")}]
        p = self.by_id.get(item_id.split(":", 1)[0])
        if not p:
            return [toast("Unknown result", True)]
        if aid != "default" and not any(a["id"] == aid for a in p.actions(it)):
            # The agenda detail page adds one action of its own.
            if (item_id, aid) != ("plugins:agenda", "join"):
                return [toast("That action is no longer available", True)]
        with self.settings.transaction() if aid == "delete" else nullcontext():
            steps = p.run(it, aid, arg, prompt=prompt) if p.id == "scripts" else p.run(it, aid, arg)
        if it.get("recordable", True) and any(s.get("type") in ("close", "launch-app", "detail") for s in steps):
            self._record(it, used_query)
        return steps

    def _record(self, it, used_query):
        try:
            self.history.record(it, used_query)
        except (OSError, ValueError):
            traceback.print_exc(file=sys.stderr)

    def _forget_pastes(self):
        with self._query_lock:
            self._paste_epoch += 1
            for entry in self._pastes.values():
                entry[-1].cancel()
            self._pastes.clear()

    def _queue_paste(self, perform, it, used_query, epoch):
        token = secrets.token_urlsafe(24)
        def expire():
            with self._query_lock:
                self._pastes.pop(token, None)
        with self._query_lock:
            if epoch != self._paste_epoch:
                return None
            if len(self._pastes) >= 8:
                self._pastes.pop(next(iter(self._pastes)))[-1].cancel()
            timer = threading.Timer(5, expire)
            timer.daemon = True
            self._pastes[token] = (perform, it, used_query, epoch, time.monotonic() + 5, timer)
            timer.start()
        return token

    def _finish_paste(self, token):
        with self._query_lock:
            entry = self._pastes.pop(token, None) if isinstance(token, str) else None
        if not entry:
            return
        perform, it, used_query, epoch, expires, timer = entry
        timer.cancel()
        # A newer paste must not lose the clipboard to an older slow copy.
        with self._paste_lock:
            if epoch != self._paste_epoch or time.monotonic() > expires:
                return
            self.settings.reload()
            if self.find(it["id"], it.get("_selection")) is None:
                util.notify("Launcher", "That result is gone")
                return
            try:
                perform()
            except util.ActionUnavailable as e:
                util.notify("Launcher", str(e))
                return
            with self._query_lock:
                if epoch != self._paste_epoch:
                    return
                self.emit({"op": "paste-ready", "token": token})
        if it.get("recordable", True):
            self._record(it, used_query)

    def _common(self, it: dict, aid: str, arg) -> list[dict]:
        item_id = it["id"]
        if aid in ("fav", "unfav"):
            favs = [f for f in self.settings.get("favourites", []) if f != item_id]
            if aid == "fav":
                favs.append(item_id)
            self.settings.set_many({"favourites": favs})
            return [toast(("Added " if aid == "fav" else "Removed ") + it["title"]), refresh()]
        if aid == "forget":
            self.history.forget(item_id)
            return [toast("Removed from recent"), refresh()]
        aliases = {a: i for a, i in self.settings.get("aliases", {}).items() if i != item_id}
        if aid == "unalias":
            self.settings.set_many({"aliases": aliases})
            return [toast("Alias removed"), refresh()]
        current = next((a for a, i in self.settings.get("aliases", {}).items() if i == item_id), "")
        return [form(f"alias:{item_id}", f"Alias for {it['title']}", [
            {"key": "alias", "label": "Alias", "type": "text", "value": current,
             "hint": "Typing exactly this puts the result first"}], icon="󰌌")]

    def submit(self, form_id: str, values: dict, request=None) -> None:
        # Form editing is a read/modify/write. Don't lock around running a
        # confirmed external script, which does not write launcher settings.
        with nullcontext() if form_id.startswith("confirm-script:") else self.settings.transaction():
            self._submit(form_id, values, request)

    def _submit(self, form_id, values, request):
        try:
            self.settings.reload()
            if form_id.startswith("alias:"):
                item_id = form_id.split(":", 1)[1]
                it = self.find(item_id)
                if not it or not it.get("recordable", True):
                    self.emit({"op": "do", "request": request, "steps": [toast("That result is gone", True)]})
                    return
                alias = str(values.get("alias") or "").strip().lower()
                aliases = {a: i for a, i in self.settings.get("aliases", {}).items() if i != item_id and a != alias}
                if alias:
                    aliases[alias] = item_id
                self.settings.set_many({"aliases": aliases})
                steps = [toast(f"Alias “{alias}” saved" if alias else "Alias removed"), set_query(alias)]
            else:
                owner = {"snippet": "snippets", "quicklink": "quicklinks", "confirm-script": "scripts",
                         "confirm-meeting": "plugins"}.get(form_id.split(":", 1)[0], "launcher")
                provider = self.by_id[owner]
                steps = (provider.submit(form_id, values if isinstance(values, dict) else {}) if self.enabled(provider)
                         else [toast("That source is disabled", True)])
        except util.ActionUnavailable as e:
            steps = [toast(str(e), True)]
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            steps = [toast(f"Could not save: {e}", True)]
        self.emit({"op": "do", "request": request, "steps": steps})

    # Main loop --------------------------------------------------------------

    def handle(self, msg: dict) -> None:
        op = msg.get("op")
        if op == "apps":
            self.by_id["apps"].set_apps(msg.get("apps") or [])
        elif op == "open":
            self._forget_pastes()
            self.by_id["plugins"].leave_query()
            self.refresh_all()
        elif op == "query":
            self.query(int(msg.get("seq") or 0), str(msg.get("q") or ""), list_guard=msg.get("listScript"))
        elif op == "actions":
            self.actions(int(msg.get("seq") or 0), str(msg.get("id") or ""), msg.get("selection"))
        elif op == "run":
            # Runs can block (op, az, pactl); keep reading queries meanwhile.
            threading.Thread(target=self.run, args=(str(msg.get("id") or ""), str(msg.get("action") or "default"),
                                                    msg.get("arg"), msg.get("selection"), msg.get("request"),
                                                    msg.get("prompt")), daemon=True).start()
        elif op == "submit":
            # A confirmed script can run for up to 30 s; keep reading queries meanwhile.
            threading.Thread(target=self.submit, args=(str(msg.get("form") or ""), msg.get("values") or {}, msg.get("request")),
                             daemon=True).start()
        elif op == "paste":
            threading.Thread(target=self._finish_paste, args=(msg.get("token"),), daemon=True).start()
        elif op == "copy":
            try:
                util.copy(str(msg.get("text") or ""))
            except util.ActionUnavailable as e:
                util.notify("Launcher", str(e))
        elif op == "stop":
            self.by_id["claude"].cancel()
        elif op == "chat":
            self.settings.reload()
            provider = self.by_id["claude"]
            turn = str(msg.get("turn") or "")
            if self.enabled(provider):
                provider.chat(turn, str(msg.get("q") or ""), str(msg.get("session") or ""))
            else:
                self.emit({"op": "chat", "turn": turn, "text": "Ask Claude is unavailable.", "done": True, "status": ""})

    def serve(self, stdin=sys.stdin) -> None:
        self.emit({"op": "hello"})
        self.refresh_all()
        while line := stdin.readline(MAX_MESSAGE + 1):
            if len(line) > MAX_MESSAGE:
                # Discard the whole oversized frame, not just its first chunk.
                while line and not line.endswith("\n"):
                    line = stdin.readline(MAX_MESSAGE + 1)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(msg, dict):
                try:
                    self.handle(msg)
                except Exception:
                    traceback.print_exc(file=sys.stderr)
