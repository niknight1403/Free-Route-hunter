from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class LocalResponseCache:
    """SQLite TTL cache for repeat requests; values stay in the local data directory."""

    def __init__(self, db_path: str = "./data/route_hunter_cache.db", default_ttl_seconds: int = 900) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.default_ttl_seconds = max(1, int(default_ttl_seconds))
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS response_cache (
                    cache_key TEXT PRIMARY KEY,
                    route_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0
                )"""
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_cache_expires ON response_cache(expires_at)")

    @staticmethod
    def build_key(namespace: str, payload: Any, route_scope: str = "any") -> str:
        canonical = json.dumps(
            {"namespace": namespace, "route_scope": route_scope, "payload": payload},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> dict[str, Any] | None:
        now = time.time()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM response_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) <= now:
                connection.execute("DELETE FROM response_cache WHERE cache_key = ?", (cache_key,))
                return None
            connection.execute("UPDATE response_cache SET hits = hits + 1 WHERE cache_key = ?", (cache_key,))
            return {
                "hit": True,
                "cache_key": row["cache_key"],
                "route_id": row["route_id"],
                "data": json.loads(row["payload_json"]),
                "created_at": float(row["created_at"]),
                "expires_at": float(row["expires_at"]),
                "hits": int(row["hits"]) + 1,
            }

    def set(self, cache_key: str, data: Any, route_id: str = "unknown", ttl_seconds: int | None = None) -> dict[str, Any]:
        now = time.time()
        ttl = self.default_ttl_seconds if ttl_seconds is None else max(1, int(ttl_seconds))
        expires_at = now + ttl
        payload_json = json.dumps(data, ensure_ascii=False, default=str)
        with self._connect() as connection:
            connection.execute("DELETE FROM response_cache WHERE expires_at <= ?", (now,))
            connection.execute(
                """INSERT INTO response_cache(cache_key, route_id, payload_json, created_at, expires_at, hits)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(cache_key) DO UPDATE SET route_id=excluded.route_id,
                    payload_json=excluded.payload_json, created_at=excluded.created_at,
                    expires_at=excluded.expires_at, hits=0""",
                (cache_key, route_id, payload_json, now, expires_at),
            )
        return {"stored": True, "cache_key": cache_key, "route_id": route_id, "expires_at": expires_at}

    def purge_expired(self) -> int:
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM response_cache WHERE expires_at <= ?", (time.time(),))
            return max(0, cursor.rowcount)


def lookup_or_store(
    action: str,
    namespace: str,
    payload: Any,
    value: Any = None,
    route_id: str = "unknown",
    route_scope: str = "any",
    ttl_seconds: int = 900,
    db_path: str = "./data/route_hunter_cache.db",
) -> dict[str, Any]:
    cache = LocalResponseCache(db_path=db_path, default_ttl_seconds=ttl_seconds)
    mode = action.strip().lower()
    if mode == "purge":
        return {"hit": False, "purged_count": cache.purge_expired()}

    key = cache.build_key(namespace, payload, route_scope)
    if mode == "lookup":
        result = cache.get(key)
        return result if result is not None else {"hit": False, "cache_key": key, "data": None}
    if mode == "store":
        return {"hit": False, **cache.set(key, value, route_id, ttl_seconds)}
    raise ValueError(f"Unsupported cache action: {action}")
