"""Real PostgreSQL integration checks. Run against a dedicated test database only."""
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from quota_store import QuotaStore
from circuit_store import CircuitStore
from state_db import StateUnavailable, connect


@pytest.fixture
def postgres(tmp_path):
    dsn = os.getenv("ROUTER_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Dedicated TLS PostgreSQL test database not configured")
    path = tmp_path / "must-not-exist.db"
    prefix = "integration:" + uuid.uuid4().hex
    yield path, dsn, prefix
    with connect(path, dsn=dsn) as db:
        db.execute("DELETE FROM quota_attempts WHERE scope=?", (prefix,))
        db.execute("DELETE FROM quota_cooldowns WHERE scope=?", (prefix,))
        db.execute("DELETE FROM route_circuits WHERE route=?", (prefix,))
    assert not path.exists()


def test_postgres_quota_concurrency_and_restart(postgres):
    path, dsn, scope = postgres
    stores = [QuotaStore(path, dsn=dsn) for _ in range(8)]
    now = time.time()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda s: s.reserve(scope, 3, 10, now=now), stores))
    assert sum(results) == 3
    restarted = QuotaStore(path, dsn=dsn)
    assert not restarted.reserve(scope, 3, 10, now=now)
    restarted.cooldown(scope, 180, now=now)
    assert not stores[0].reserve(scope, 3, 10, now=now+120)
    assert stores[0].reserve(scope, 3, 10, now=now+181)


def test_postgres_exclusive_recovery(postgres):
    path, dsn, route = postgres
    first = CircuitStore(path, dsn=dsn)
    now = time.time()
    ticket = first.admit(route, now=now)
    first.complete(route, ticket, False, 503, retry_after=60, now=now)
    stores = [CircuitStore(path, dsn=dsn) for _ in range(8)]
    assert stores[0].admit(route, now=now+30) is None
    with ThreadPoolExecutor(max_workers=8) as pool:
        tickets = list(pool.map(lambda s: s.admit(route, now=now+61), stores))
    admitted = [t for t in tickets if t is not None]
    assert len(admitted) == 1
    first.complete(route, ticket, True, now=now+62)
    assert first.admit(route, now=now+63) is None
    first.complete(route, admitted[0], True, now=now+64)
    assert stores[1].admit(route, now=now+65)[1] == ""


def test_postgres_unavailable_never_creates_sqlite(tmp_path):
    path = tmp_path / "forbidden-fallback.db"
    with pytest.raises(StateUnavailable):
        QuotaStore(path, dsn="postgresql://127.0.0.1:1/unreachable")
    assert not path.exists()
