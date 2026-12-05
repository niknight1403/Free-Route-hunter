"""Transactional state connection for SQLite or explicitly configured PostgreSQL.

Only internal, fixed SQL statements are accepted by the stores. A transaction
advisory lock serializes state mutations across PostgreSQL router instances.
No fallback to local SQLite is permitted when remote storage fails.
"""
from contextlib import contextmanager
import sqlite3

class StateUnavailable(RuntimeError):
    pass

class PostgresConnection:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            return self.conn.execute("SELECT pg_advisory_xact_lock(724816203)")
        sql = sql.replace("?", "%s").replace(" REAL ", " DOUBLE PRECISION ")
        sql = sql.replace("max(until_ts,excluded.until_ts)", "GREATEST(quota_cooldowns.until_ts,excluded.until_ts)")
        sql = sql.replace("micro_usd=micro_usd+excluded.micro_usd", "micro_usd=router_reservations.micro_usd+excluded.micro_usd")
        if sql.startswith("INSERT OR IGNORE INTO route_circuits "):
            sql = sql.replace("INSERT OR IGNORE", "INSERT", 1) + " ON CONFLICT(route) DO NOTHING"
        return self.conn.execute(sql, params)

@contextmanager
def connect(path, timeout=5, *, dsn=None):
    if not dsn:
        conn = sqlite3.connect(path, timeout=timeout)
        try:
            with conn:
                yield conn
        finally:
            conn.close()
        return
    try:
        import psycopg
    except ImportError:
        raise StateUnavailable("PostgreSQL state driver missing") from None
    try:
        with psycopg.connect(dsn, connect_timeout=max(1, int(timeout)), sslmode="verify-full") as conn:
            conn.execute("SET LOCAL lock_timeout = '5000ms'")
            conn.execute("SET LOCAL statement_timeout = '10000ms'")
            conn.execute("SELECT pg_advisory_xact_lock(724816203)")
            yield PostgresConnection(conn)
    except psycopg.Error:
        raise StateUnavailable("Persistent PostgreSQL state unavailable") from None
