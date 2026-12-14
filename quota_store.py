"""Atomic rolling request budgets shared by processes using one SQLite file."""
import math
import os
from state_db import connect
import time
from pathlib import Path


class QuotaStore:
    def __init__(self, path, *, dsn=None):
        self.dsn = os.environ.get('ROUTER_STATE_DATABASE_URL') if dsn is None else dsn
        self.path = str(path)
        if not self.dsn:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with connect(self.path, timeout=10, dsn=self.dsn) as db:
            db.execute("CREATE TABLE IF NOT EXISTS quota_attempts (scope TEXT NOT NULL, ts REAL NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS quota_scope_ts ON quota_attempts(scope, ts)")
            db.execute("CREATE TABLE IF NOT EXISTS quota_cooldowns (scope TEXT PRIMARY KEY, until_ts REAL NOT NULL)")

    def reserve(self, scope, rpm, rpd=None, reserve_ratio=0.15, now=None):
        """Count attempts before dispatch; failed requests are never refunded."""
        ts = time.time() if now is None else float(now)
        if not math.isfinite(ts) or rpm < 1 or (rpd is not None and rpd < 1) or not 0 <= reserve_ratio < 1:
            raise ValueError("Invalid quota settings")
        daily = math.floor(rpd * (1 - reserve_ratio)) if rpd is not None else None
        with connect(self.path, timeout=10, dsn=self.dsn) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM quota_attempts WHERE ts <= ?", (ts - 86400,))
            cooldown = db.execute("SELECT until_ts FROM quota_cooldowns WHERE scope=?", (scope,)).fetchone()
            if cooldown and cooldown[0] > ts:
                return False
            minute = db.execute("SELECT COUNT(*) FROM quota_attempts WHERE scope=? AND ts>?", (scope, ts-60)).fetchone()[0]
            day = db.execute("SELECT COUNT(*) FROM quota_attempts WHERE scope=?", (scope,)).fetchone()[0]
            if minute >= rpm or (daily is not None and day >= daily):
                return False
            db.execute("INSERT INTO quota_attempts VALUES (?,?)", (scope, ts))
            return True

    def snapshot(self, limits, now=None):
        """Read local rolling ceilings without consuming any request allowance."""
        ts = time.time() if now is None else float(now)
        if not math.isfinite(ts):
            raise ValueError("Invalid snapshot time")
        result = {}
        with connect(self.path, timeout=10, dsn=self.dsn) as db:
            for scope, rpm, rpd in limits:
                daily = math.floor(rpd * .85)
                minute = db.execute("SELECT COUNT(*) FROM quota_attempts WHERE scope=? AND ts>?", (scope, ts-60)).fetchone()[0]
                day = db.execute("SELECT COUNT(*) FROM quota_attempts WHERE scope=? AND ts>?", (scope, ts-86400)).fetchone()[0]
                row = db.execute("SELECT until_ts FROM quota_cooldowns WHERE scope=?", (scope,)).fetchone()
                wait = max(0, math.ceil(row[0]-ts)) if row else 0
                result[scope] = {"rpmRemaining": max(0, rpm-minute), "rpdRemaining": max(0, daily-day),
                                 "cooldownSeconds": wait, "localRpmLimit": rpm, "localRpdLimit": daily,
                                 "eligible": minute < rpm and day < daily and wait == 0}
        return result

    def cooldown(self, scope, seconds, now=None):
        ts = time.time() if now is None else float(now)
        if not math.isfinite(ts) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Invalid cooldown")
        with connect(self.path, timeout=10, dsn=self.dsn) as db:
            db.execute("INSERT INTO quota_cooldowns VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET until_ts=max(until_ts,excluded.until_ts)", (scope, ts+seconds))
