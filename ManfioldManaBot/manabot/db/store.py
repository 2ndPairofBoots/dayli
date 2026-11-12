"""Thin persistence layer over SQLite (WAL mode).

SQLite is the right size for a single-account bot: one writer, ACID transactions,
no server to operate, and the whole state is one file that survives restarts.
Writes are serialised with a lock; statements are sub-millisecond, so they are
called directly from the event loop.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .schema import AUDIT_TRIGGERS, MIGRATIONS


def now() -> float:
    return time.time()


def _row_factory(cursor: sqlite3.Cursor, row: tuple) -> dict[str, Any]:
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        self._conn.row_factory = _row_factory
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._migrate()

    # ---- schema ------------------------------------------------------------
    def _migrate(self) -> None:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()["user_version"]
            for i, script in enumerate(MIGRATIONS, start=1):
                if i > version:
                    self._conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version={i};\nCOMMIT;")
            self._conn.executescript(AUDIT_TRIGGERS)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- primitives --------------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, rows)

    def query(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> dict[str, Any] | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] | dict[str, Any] = (), default: Any = None) -> Any:
        row = self.one(sql, params)
        if not row:
            return default
        value = next(iter(row.values()))
        return default if value is None else value

    @contextmanager
    def tx(self) -> Iterator[None]:
        """Atomic transaction. Nested use joins the outer transaction."""
        with self._lock:
            outer = self._tx_depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth += 1
            try:
                yield
            except BaseException:
                self._tx_depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            else:
                self._tx_depth -= 1
                if outer:
                    self._conn.execute("COMMIT")

    def insert(self, table: str, row: dict[str, Any]) -> int:
        cols = ", ".join(row)
        marks = ", ".join(f":{c}" for c in row)
        cur = self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", _encode(row))
        return int(cur.lastrowid or 0)

    def update(self, table: str, where: dict[str, Any], values: dict[str, Any]) -> int:
        sets = ", ".join(f"{c} = :v_{c}" for c in values)
        conds = " AND ".join(f"{c} = :w_{c}" for c in where)
        params = {f"v_{k}": v for k, v in _encode(values).items()}
        params.update({f"w_{k}": v for k, v in where.items()})
        return self.execute(f"UPDATE {table} SET {sets} WHERE {conds}", params).rowcount

    # ---- key/value runtime state ------------------------------------------
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def kv_set(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO kv (key, value, updated_ts) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_ts = excluded.updated_ts",
            (key, json.dumps(value), now()),
        )

    # ---- audit + events ----------------------------------------------------
    def audit(self, actor: str, action: str, **details: Any) -> None:
        """Append to the tamper-resistant audit log (updates/deletes are blocked by trigger)."""
        self.execute(
            "INSERT INTO audit_log (ts, actor, action, details) VALUES (?, ?, ?, ?)",
            (now(), actor, action, json.dumps(details, default=str)),
        )

    def event(self, level: str, component: str, message: str, **data: Any) -> None:
        self.execute(
            "INSERT INTO events (ts, level, component, message, data) VALUES (?, ?, ?, ?, ?)",
            (now(), level, component, message[:2000], json.dumps(data, default=str)),
        )

    def prune(self, snapshot_days: int = 45, event_days: int = 30) -> None:
        cutoff = now()
        self.execute("DELETE FROM market_snapshots WHERE ts < ?", (cutoff - snapshot_days * 86400,))
        self.execute("DELETE FROM events WHERE ts < ?", (cutoff - event_days * 86400,))


def _encode(row: dict[str, Any]) -> dict[str, Any]:
    """JSON-encode containers and coerce bools so rows can be bound directly."""
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, (dict, list, tuple)):
            out[key] = json.dumps(value, default=str)
        elif isinstance(value, bool):
            out[key] = int(value)
        else:
            out[key] = value
    return out


def loads(value: Any, default: Any = None) -> Any:
    """Decode a JSON column, tolerating NULL and already-decoded values."""
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default
