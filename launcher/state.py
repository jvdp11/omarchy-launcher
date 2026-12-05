"""What you use: a frecency score per item, and the items themselves so the
home view can show recent ones without asking every source again.

~/.local/state/omarchy-launcher/history.json
"""

from __future__ import annotations

import json
import math
import threading
import time

from .util import STATE, read_bounded, write_private_json

HALF_LIFE = 7 * 24 * 3600   # a use counts half as much a week later
KEEP = 400
PRIVATE = ("onepassword:", "clipboard:")


class History:
    def __init__(self, path=STATE / "history.json"):
        self.path = path
        self._lock = threading.Lock()
        self.entries: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(read_bounded(self.path), parse_constant=lambda _: None)
            if isinstance(data, dict):
                # 1Password items never belong on disk (older versions wrote them).
                for key, entry in data.items():
                    if key.startswith(PRIVATE) or not isinstance(entry, dict):
                        continue
                    it = entry.get("item")
                    if not isinstance(it, dict) or it.get("id") != key or not isinstance(it.get("title"), str):
                        continue
                    queries = entry.get("queries")
                    # State supplies ranking and labels, never provider instructions.
                    try:
                        at, score = float(entry["at"]), float(entry["score"])
                    except (KeyError, OverflowError, TypeError, ValueError):
                        at = score = 0.0
                    self.entries[key] = {"item": {"id": key, "title": it["title"]},
                                         "at": at if math.isfinite(at) else 0.0,
                                         "score": score if math.isfinite(score) and score >= 0 else 0.0,
                                         "queries": [q[:512] for q in queries[:5] if isinstance(q, str)]
                                         if isinstance(queries, list) else []}
                if len(self.entries) > KEEP:
                    now = time.time()
                    self.entries = dict(sorted(self.entries.items(), key=lambda pair: self._decayed(pair[1], now),
                                               reverse=True)[:KEEP])
        except (OSError, ValueError, RecursionError):
            self.entries = {}

    def _save(self, entries) -> None:
        write_private_json(self.path, entries)
        self.entries = entries

    def record(self, item: dict, query: str = "") -> None:
        """Count one use of an item; remember what it looked like."""
        if item["id"].startswith(PRIVATE) or not item.get("recordable", True):
            return
        now = time.time()
        with self._lock:
            entries = dict(self.entries)
            e = dict(entries.get(item["id"], {}))
            e["score"] = self._decayed(e, now) + 1.0
            e["at"] = now
            e["item"] = {"id": item["id"], "title": item["title"]}
            if query:
                # The search that found it, so typing it again ranks it first.
                query = query[:512]
                qs = [q for q in e.get("queries", []) if q != query][:4]
                e["queries"] = [query] + qs
            entries[item["id"]] = e
            if len(entries) > KEEP:
                ranked = sorted(entries.items(), key=lambda kv: self._decayed(kv[1], now))
                for k, _ in ranked[: len(entries) - KEEP]:
                    del entries[k]
            self._save(entries)

    @staticmethod
    def _decayed(e: dict, now: float) -> float:
        if not e:
            return 0.0
        try:
            at, score = float(e.get("at", now)), float(e.get("score", 0))
        except (OverflowError, TypeError, ValueError):
            return 0.0
        if not math.isfinite(at) or not math.isfinite(score) or score < 0:
            return 0.0
        return score * math.pow(0.5, max(0.0, now - at) / HALF_LIFE)

    def boost(self, item_id: str, query: str = "") -> float:
        """Extra ranking points for an item: 0 for never used, up to ~250."""
        e = self.entries.get(item_id)
        if not e:
            return 0.0
        b = min(200.0, 60.0 * math.log1p(self._decayed(e, time.time())))
        if query and query in e.get("queries", []):
            b += 150.0
        return b

    def recent(self, limit: int | None = 8) -> list[dict]:
        now = time.time()
        with self._lock:
            ranked = sorted(self.entries.values(), key=lambda e: self._decayed(e, now), reverse=True)
            return [dict(e["item"]) for e in ranked[:limit] if isinstance(e.get("item"), dict)]

    def snapshot(self, item_id: str) -> dict | None:
        e = self.entries.get(item_id)
        return dict(e["item"]) if e and isinstance(e.get("item"), dict) else None

    def forget(self, item_id: str) -> None:
        with self._lock:
            if item_id in self.entries:
                entries = dict(self.entries)
                del entries[item_id]
                self._save(entries)

    def clear(self) -> None:
        with self._lock:
            self._save({})
