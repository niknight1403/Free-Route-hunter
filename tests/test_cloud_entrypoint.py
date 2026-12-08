import sys
import pytest
import route_hunter_runner as runner
import unified_router


def test_cloud_entrypoint_checks_configuration_before_any_local_state(tmp_path, monkeypatch, capsys):
    db = tmp_path / "unused" / "state.db"
    monkeypatch.setenv("ROUTER_REQUIRE_POSTGRES", "true")
    monkeypatch.delenv("ROUTER_STATE_DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["route_hunter_runner.py", "--serve", "--cache-db", str(db)])
    assert runner.main() == 2
    assert "Persistent PostgreSQL state is required" in capsys.readouterr().err
    assert not db.parent.exists()


def test_server_entrypoint_does_not_construct_cli_runner(tmp_path, monkeypatch):
    db = tmp_path / "unused" / "state.db"
    def forbidden(*args, **kwargs):
        pytest.fail("HTTP mode must not instantiate the CLI runner")
    monkeypatch.setattr(runner, "FreeRouteHunterRunner", forbidden)
    captured = []
    monkeypatch.setattr(unified_router, "serve", lambda config, path: captured.append((config, path)))
    monkeypatch.setattr(sys, "argv", ["route_hunter_runner.py", "--serve", "--cache-db", str(db)])
    assert runner.main() == 0
    assert captured[0][0]["meta"]["policy"] == "STRICT_FREE_ONLY"
    assert captured[0][1] == str(db.resolve())
    assert not db.parent.exists()
