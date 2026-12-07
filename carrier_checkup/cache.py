"""Small SQLite response cache.

Stores JSON payloads with the time they were saved. The cache itself never deletes on
read: the caller decides what counts as fresh (TTL) and what is still acceptable as a
stale fallback when FMCSA is down. That split is what makes graceful degradation possible.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS responses (
    key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    stored_at REAL NOT NULL
)
"""


@dataclass(frozen=True)
class CacheEntry:
    payload: Any
    stored_at: float

    def age(self, now: float) -> float:
        return max(0.0, now - self.stored_at)


class SqliteCache:
    """Thread-safe key/value cache. Use path ":memory:" in tests."""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def get(self, key: str) -> CacheEntry | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, stored_at FROM responses WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row[0])
        except json.JSONDecodeError:
            return None
        return CacheEntry(payload=payload, stored_at=float(row[1]))

    def set(self, key: str, payload: Any) -> CacheEntry:
        entry = CacheEntry(payload=payload, stored_at=self._clock())
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO responses (key, payload, stored_at) VALUES (?, ?, ?)",
                (key, json.dumps(payload, separators=(",", ":")), entry.stored_at),
            )
            self._conn.commit()
        return entry

    def purge_older_than(self, max_age_seconds: float) -> int:
        cutoff = self._clock() - max_age_seconds
        with self._lock:
            cur = self._conn.execute("DELETE FROM responses WHERE stored_at < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
