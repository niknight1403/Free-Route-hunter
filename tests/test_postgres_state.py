"""Real PostgreSQL integration checks. Run against a dedicated test database only."""
import os
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from quota_store import QuotaStore
from circuit_store import CircuitStore
from state_db import StateUnavailable, connect
from unified_router import Budget, UnifiedRouter
from route_hunter_runner import _resolve_env_placeholders
from pathlib import Path


@pytest.fixture
def postgres(tmp_path):
    dsn = os.getenv("ROUTER_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Dedicated TLS PostgreSQL test database not configured")
    path = tmp_path / "must-not-exist.db"
    prefix = "integration:" + uuid.uuid4().hex
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    schema = "frh_" + uuid.uuid4().hex
    with psycopg.connect(dsn, sslmode="verify-full") as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    isolated = make_conninfo(dsn, options="-c search_path=" + schema)
    try:
        yield path, isolated, prefix
        assert not path.exists()
    finally:
        with psycopg.connect(dsn, sslmode="verify-full") as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_postgres_quota_concurrency_and_restart(postgres):
    path, dsn, scope = postgres
    stores = [QuotaStore(path, dsn=dsn) for _ in range(8)]
    now = time.time()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda s: s.reserve(scope, 3, 10, now=now), stores))
    assert sum(results) == 3
    snapshot = stores[0].snapshot([(scope, 3, 10)], now=now)[scope]
    assert snapshot["rpmRemaining"] == 0 and snapshot["rpdRemaining"] == 5
    assert snapshot["eligible"] is False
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


def test_postgres_budget_and_catalog_in_dedicated_schema(postgres):
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg import sql

    path, dsn, prefix = postgres
    schema = "frh_" + uuid.uuid4().hex
    # Isolate budget day and provider catalog keys from every other test.
    with psycopg.connect(dsn, sslmode="verify-full") as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    isolated = make_conninfo(dsn, options="-c search_path=" + schema)
    try:
        budgets = [Budget(path, 200, dsn=isolated) for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda b: b.reserve(100), budgets))
        assert sum(outcomes) == 2
        assert not Budget(path, 200, dsn=isolated).reserve(1)

        config = json.loads((Path(__file__).resolve().parents[1] / "routes.json").read_text())
        config = _resolve_env_placeholders(config)
        env = {
            "ROUTER_STATE_DATABASE_URL": isolated,
            "OPENROUTER_API_KEY": "unit-fixture",
            "ROUTER_OPENROUTER_FREE_CONFIRMED": "true",
        }
        calls = []
        def transport(url, *_):
            calls.append(url)
            return 200, {"data": [{"id":"vendor/test:free",
                "pricing":{"prompt":"0","completion":"0"},
                "architecture":{"output_modalities":["text"]}}]}, None
        first = UnifiedRouter(config, path, env=env, transport=transport)
        assert first._discovery() == ("vendor/test:free",)
        second = UnifiedRouter(config, path, env=env,
            transport=lambda *_: pytest.fail("Fresh PostgreSQL catalog must survive restart"))
        assert second._discovery() == ("vendor/test:free",)
        assert len(calls) == 1
        assert not path.exists()
    finally:
        with psycopg.connect(dsn, sslmode="verify-full") as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
