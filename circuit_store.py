"""Persistent circuit breaker with atomic half-open leases and fenced results."""
import math
import random
from state_db import connect
import time
import uuid


class CircuitStore:
    def __init__(self, path, *, dsn=None):
        self.dsn = dsn
        self.path = str(path)
        with connect(self.path, timeout=5, dsn=self.dsn) as db:
            db.execute("CREATE TABLE IF NOT EXISTS route_circuits (route TEXT PRIMARY KEY, failures INTEGER NOT NULL, until_ts REAL NOT NULL, cooldown REAL NOT NULL, generation INTEGER NOT NULL, probe TEXT NOT NULL, lease_until REAL NOT NULL)")

    def admit(self, route, now=None):
        """Return (generation, probe token), or None if quarantined."""
        ts = time.time() if now is None else float(now)
        with connect(self.path, timeout=5, dsn=self.dsn) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO route_circuits VALUES (?,0,0,0,0,'',0)", (route,))
            failures, until, cooldown, generation, probe, lease = db.execute(
                "SELECT failures,until_ts,cooldown,generation,probe,lease_until FROM route_circuits WHERE route=?", (route,)).fetchone()
            if until > ts or lease > ts:
                return None
            if cooldown > 0:
                probe = uuid.uuid4().hex
                generation += 1
                db.execute("UPDATE route_circuits SET generation=?,probe=?,lease_until=? WHERE route=?", (generation,probe,ts+300,route))
                return generation, probe
            return generation, ''

    def complete(self, route, ticket, success, status=200, retry_after=0, now=None):
        ts = time.time() if now is None else float(now)
        with connect(self.path, timeout=5, dsn=self.dsn) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT failures,until_ts,cooldown,generation,probe,lease_until FROM route_circuits WHERE route=?", (route,)).fetchone()
            if row is None:
                return
            failures, until, cooldown, generation, probe, lease = row
            if ticket != (generation, probe) or (probe and lease <= ts):
                return
            if success:
                db.execute("UPDATE route_circuits SET failures=0,until_ts=0,cooldown=0,generation=generation+1,probe='',lease_until=0 WHERE route=?", (route,))
                return
            failures += 1
            base = {429:60, 503:20, 404:120, 402:1800, 401:300, 403:300, 451:1800}.get(status,0)
            if base or failures >= 3 or probe:
                retry = float(retry_after or 0)
                retry = retry if math.isfinite(retry) else 0
                delay = min(1800, max(base, 120 if not base else base, cooldown*2) * random.uniform(1,1.2))
                delay = max(delay,retry)
                db.execute("UPDATE route_circuits SET failures=?,until_ts=?,cooldown=?,generation=generation+1,probe='',lease_until=0 WHERE route=?", (failures,ts+delay,delay,route))
            else:
                db.execute("UPDATE route_circuits SET failures=? WHERE route=?", (failures,route))

    def abandon(self, route, ticket):
        """Release an unused probe without recording a provider failure."""
        if ticket[1]:
            with connect(self.path, timeout=5, dsn=self.dsn) as db:
                db.execute("UPDATE route_circuits SET probe='',lease_until=0 WHERE route=? AND generation=? AND probe=?", (route,*ticket))
