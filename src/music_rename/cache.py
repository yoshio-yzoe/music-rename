"""SQLite-backed response cache with TTL."""

from __future__ import annotations

import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path

_SCHEMA = "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, body BLOB, stored REAL)"


class Cache:
    def __init__(
        self,
        path: Path | str,
        ttl_days: float = 30,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path != ":memory:" else None
        self.ttl_sec = ttl_days * 86400
        self.clock = clock
        self._conn = self._open(str(path))

    def _open(self, target: str) -> sqlite3.Connection:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(target)
            conn.execute(_SCHEMA)
            conn.execute("SELECT COUNT(*) FROM responses").fetchone()
        except sqlite3.DatabaseError:
            if self.path is None:
                raise
            print(f"warning: cache {self.path} is corrupt; recreating it", file=sys.stderr)
            self.path.unlink(missing_ok=True)
            conn = sqlite3.connect(target)
            conn.execute(_SCHEMA)
        return conn

    def get(self, key: str) -> bytes | None:
        row = self._conn.execute(
            "SELECT body, stored FROM responses WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        body, stored = row
        if self.ttl_sec >= 0 and self.clock() - float(stored) > self.ttl_sec:
            return None
        return bytes(body)

    def put(self, key: str, body: bytes) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO responses (key, body, stored) VALUES (?, ?, ?)",
            (key, body, self.clock()),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
