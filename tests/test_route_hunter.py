from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from plugins.cache import lookup_or_store
from plugins.json_validator import extract_json_payload, repair_json_string, validate_and_repair
from route_hunter_runner import FreeRouteHunterRunner, GeneratorAgentHook, _RetryableRouteError


@pytest.fixture
def sample_routes_config() -> dict[str, Any]:
    llm_routes = [
        {
            "id": "llm_primary_free",
            "label": "Primary free LLM",
            "kind": "llm",
            "provider": "openrouter",
            "endpoint": "https://openrouter.ai/api/v1/chat/completions",
            "auth": {"type": "bearer", "env_var": "OPENROUTER_API_KEY"},
            "model": "google/gemma-4-31b-it:free",
            "cost": 0.0,
            "free_only": True,
            "rate_limit_profile": "openrouter_free_tier",
            "timeout_ms": 5000,
            "priority": 1,
            "status": "active",
        },
        {
            "id": "llm_secondary_free",
            "label": "Local free LLM",
            "kind": "llm",
            "provider": "ollama_local",
            "endpoint": "http://127.0.0.1:11434/api/chat",
            "auth": {"type": "none"},
            "model": "qwen2.5:7b",
            "cost": 0.0,
            "free_only": True,
            "rate_limit_profile": "local_mcp_and_plugin",
            "timeout_ms": 5000,
            "priority": 2,
            "status": "unverified_or_local",
        },
    ]
    return {
        "meta": {"name": "Test Free Route Hunter", "version": "1.0.0", "policy": "STRICT_FREE_ONLY", "max_cost_per_request": 0.0},
        "rate_limit_rules": {
            "global_defaults": {
                "retry_on_status": [408, 425, 429, 500, 502, 503, 504, 599],
                "max_retries_per_route": 1,
                "base_backoff_ms": 10,
                "max_backoff_ms": 50,
                "jitter_factor": 0.1,
                "cooldown_on_exhausted_ms": 200,
            },
            "profiles": {
                "openrouter_free_tier": {"rpm_limit": 60, "rpd_limit": 1000, "min_interval_ms": 0},
                "public_api_polite": {"rpm_limit": 60, "rpd_limit": 1000, "min_interval_ms": 0},
                "local_mcp_and_plugin": {"rpm_limit": 120, "rpd_limit": 5000, "min_interval_ms": 0},
            },
        },
        "routes": {
            "llm": llm_routes,
            "api": [
                {
                    "id": "api_wiki_test",
                    "label": "Wiki Test API",
                    "kind": "api",
                    "method": "GET",
                    "endpoint": "https://en.wikipedia.org/api/rest_v1/page/summary/{title}",
                    "auth": {"type": "none"},
                    "cost": 0.0,
                    "free_only": True,
                    "rate_limit_profile": "public_api_polite",
                    "timeout_ms": 5000,
                    "priority": 1,
                    "status": "active",
                }
            ],
            "mcp": [
                {
                    "id": "mcp_fetch_test",
                    "label": "MCP Fetch Test",
                    "kind": "mcp",
                    "transport": "stdio",
                    "command": "uvx",
                    "args": ["mcp-server-fetch"],
                    "cost": 0.0,
                    "free_only": True,
                    "rate_limit_profile": "local_mcp_and_plugin",
                    "timeout_ms": 5000,
                    "status": "active",
                },
                {
                    "id": "mcp_sqlite_memory",
                    "label": "SQLite Memory",
                    "kind": "mcp",
                    "transport": "stdio",
                    "command": "uvx",
                    "args": ["mcp-server-sqlite"],
                    "cost": 0.0,
                    "free_only": True,
                    "rate_limit_profile": "local_mcp_and_plugin",
                    "timeout_ms": 5000,
                    "status": "active",
                },
            ],
            "plugins": [],
        },
        "fallback_chains": {
            "default_reasoning_chain": {
                "steps": [
                    {"type": "plugin", "route_id": "plugin_response_cache", "on_hit": "return_cached"},
                    {"type": "llm_group", "route_ids": ["llm_primary_free", "llm_secondary_free"], "mode": "ordered_failover"},
                    {"type": "plugin", "route_id": "plugin_json_schema_validator", "on_fail": "retry_with_repair_prompt"},
                    {"type": "mcp", "route_id": "mcp_sqlite_memory", "action": "record_telemetry"},
                ]
            },
            "research_and_grounding_chain": {
                "steps": [
                    {"type": "plugin", "route_id": "plugin_response_cache", "on_hit": "return_cached"},
                    {"type": "api_group", "route_ids": ["api_wiki_test"], "mode": "first_valid_response"},
                    {"type": "mcp", "route_id": "mcp_fetch_test", "rpc_method": "tools/list", "optional": True},
                    {"type": "llm_group", "route_ids": ["llm_primary_free", "llm_secondary_free"], "mode": "ordered_failover"},
                    {"type": "plugin", "route_id": "plugin_response_cache", "action": "store_result"},
                ]
            },
        },
        "generator_agent": {
            "enabled": True,
            "constraints": {
                "strict_free_only": True,
                "no_hardcoded_secrets": True,
                "require_dry_run_validation": True,
                "mark_untested_routes": "unverified_or_local",
            },
            "output_targets": {"route_definitions": "./generated/routes_patch.json"},
        },
    }


@pytest.fixture
def runner_with_config(tmp_path: Path, sample_routes_config: dict[str, Any]) -> FreeRouteHunterRunner:
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps(sample_routes_config), encoding="utf-8")
    return FreeRouteHunterRunner(str(routes_file), str(tmp_path / "cache.db"))


def test_json_validator_extracts_and_repairs_trailing_commas() -> None:
    raw = 'Result: ```json\n{"status":"ok","count":2,}\n```'
    repaired = repair_json_string(extract_json_payload(raw))
    result = validate_and_repair(repaired, {"type": "object", "required": ["status", "count"]})
    assert result["valid"] is True
    assert result["data"] == {"status": "ok", "count": 2}


def test_json_validator_uses_repair_callback() -> None:
    def repair_cb(broken: str, error_reason: str) -> str:
        assert broken and error_reason
        return '{"fixed": true, "source": "callback"}'

    result = validate_and_repair("not json", {"type": "object", "required": ["fixed"]}, repair_cb, 1)
    assert result["valid"] is True
    assert result["repaired"] is True
    assert result["data"]["fixed"] is True


def test_cache_store_lookup_and_expiry(tmp_path: Path) -> None:
    db_path = str(tmp_path / "cache.db")
    payload = {"prompt": "hello"}
    assert not lookup_or_store("lookup", "test", payload, db_path=db_path)["hit"]
    lookup_or_store("store", "test", payload, value={"answer": 42}, route_id="llm_primary_free", db_path=db_path)
    hit = lookup_or_store("lookup", "test", payload, db_path=db_path)
    assert hit["hit"] and hit["data"] == {"answer": 42}
    assert hit["route_id"] == "llm_primary_free"

    expired = {"prompt": "old"}
    lookup_or_store("store", "test", expired, value="stale", ttl_seconds=1, db_path=db_path)
    with patch("plugins.cache.time.time", return_value=10**12):
        assert not lookup_or_store("lookup", "test", expired, db_path=db_path)["hit"]


def test_generator_hook_uses_valid_free_llm_proposal(tmp_path: Path, sample_routes_config: dict[str, Any]) -> None:
    response = json.dumps({
        "id": "api_llm_synthesized_meteo",
        "label": "Generated Open-Meteo route",
        "kind": "api",
        "method": "GET",
        "endpoint": "https://api.open-meteo.com/v1/forecast",
        "cost": 0.0,
        "rate_limit_profile": "public_api_polite",
        "timeout_ms": 8000,
    })
    hook = GeneratorAgentHook(sample_routes_config, tmp_path, llm_caller=MagicMock(return_value=response))
    result = hook.trigger_on_chain_failure("api", "research_and_grounding_chain", ["api_wiki_test"], "all_api_routes_failed")
    assert result["accepted"] and result["source"] == "llm_synthesis"
    assert result["route"]["free_only"] is True
    assert result["route"]["status"] == "unverified_or_local"
    saved = json.loads(Path(result["patch_file"]).read_text(encoding="utf-8"))
    assert saved["patches"][0]["activation"] == "manual_review_required"


def test_generator_hook_uses_static_fallback_after_invalid_proposal(tmp_path: Path, sample_routes_config: dict[str, Any]) -> None:
    paid = json.dumps({
        "id": "api_paid_bad",
        "label": "Paid endpoint",
        "kind": "api",
        "endpoint": "https://paid.example/v1",
        "cost": 0.01,
        "rate_limit_profile": "public_api_polite",
        "timeout_ms": 5000,
    })
    hook = GeneratorAgentHook(sample_routes_config, tmp_path, llm_caller=MagicMock(return_value=paid))
    result = hook.trigger_on_chain_failure("llm", "default_reasoning_chain", ["llm_primary_free", "llm_secondary_free"], "failed")
    assert result["accepted"] and result["source"] == "static_fallback"
    assert result["route"]["cost"] == 0
    assert result["route"]["status"] == "unverified_or_local"


def test_generator_rejects_embedded_secret(tmp_path: Path, sample_routes_config: dict[str, Any]) -> None:
    hook = GeneratorAgentHook(sample_routes_config, tmp_path)
    proposal = {
        "id": "api_secret_route",
        "label": "bad",
        "kind": "api",
        "endpoint": "https://example.org",
        "cost": 0,
        "free_only": True,
        "rate_limit_profile": "public_api_polite",
        "timeout_ms": 1000,
        "api_key": "sk-12345678901234567890",
    }
    valid, errors = hook.dry_run_validate_route(proposal)
    assert not valid
    assert any("secret" in error.lower() for error in errors)


def test_call_mcp_route_parses_jsonrpc(runner_with_config: FreeRouteHunterRunner) -> None:
    route = runner_with_config.route_index["mcp_fetch_test"]
    response = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "fetch"}]}})
    fake_proc = MagicMock(returncode=0, stdout=f"{response}\n", stderr="")
    with patch("route_hunter_runner.subprocess.run", return_value=fake_proc) as mock_run:
        result = runner_with_config._call_mcp_route(route, "tools/list", {})
    assert result == {"tools": [{"name": "fetch"}]}
    mock_run.assert_called_once()
    assert "initialize" in mock_run.call_args.kwargs["input"]
    assert '"method": "tools/list"' in mock_run.call_args.kwargs["input"]
    assert mock_run.call_args.kwargs["shell"] is False


def test_call_mcp_tool_requires_exact_allowlist(runner_with_config: FreeRouteHunterRunner) -> None:
    route = runner_with_config.route_index["mcp_fetch_test"]
    with patch("route_hunter_runner.subprocess.run") as spawn:
        with pytest.raises(Exception, match="allowed_tools"):
            runner_with_config._call_mcp_route(route, "tools/call", {"name": "delete_everything", "arguments": {}})
    spawn.assert_not_called()


def test_call_mcp_route_timeout_is_retryable(runner_with_config: FreeRouteHunterRunner) -> None:
    route = runner_with_config.route_index["mcp_fetch_test"]
    with patch("route_hunter_runner.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="uvx", timeout=5)):
        with pytest.raises(_RetryableRouteError) as error:
            runner_with_config._call_mcp_route(route)
    assert error.value.status == 504


def test_generated_mcp_route_is_never_executed(runner_with_config: FreeRouteHunterRunner) -> None:
    route = dict(runner_with_config.route_index["mcp_fetch_test"])
    route["generated_by"] = "generator_agent_llm"
    with patch("route_hunter_runner.subprocess.run") as spawn:
        with pytest.raises(Exception, match="reviewed and activated manually"):
            runner_with_config._call_mcp_route(route)
    spawn.assert_not_called()


def test_run_chain_failover_schema_validation_and_cache(runner_with_config: FreeRouteHunterRunner, monkeypatch) -> None:
    monkeypatch.setenv("ROUTER_OPENROUTER_FREE_CONFIRMED", "true")
    monkeypatch.setenv("ROUTER_OPENROUTER_PUBLIC_PROMPTS_ONLY", "true")
    schema = {"type": "object", "required": ["summary"]}
    with (
        patch.object(
            runner_with_config,
            "_call_llm_route",
            side_effect=[
                _RetryableRouteError("429 Too Many Requests", status=429),
                '```json\n{"summary": "Route chain succeeded."}\n```',
            ],
        ),
        patch.object(runner_with_config, "_compute_backoff_s", return_value=0.0),
    ):
        first = runner_with_config.run_chain("default_reasoning_chain", "Give a JSON summary.", json_schema=schema)
    assert not runner_with_config.quota_store.reserve("provider:openrouter", 60)

    assert first["cached"] is False
    assert first["route_id"] == "llm_secondary_free"
    assert first["output"] == {"summary": "Route chain succeeded."}
    with patch.object(runner_with_config, "_call_llm_route", side_effect=AssertionError("cache miss")):
        second = runner_with_config.run_chain("default_reasoning_chain", "Give a JSON summary.", json_schema=schema)
    assert second["cached"] is True
    assert second["output"] == first["output"]


def test_research_chain_caches_validated_schema_output(runner_with_config: FreeRouteHunterRunner) -> None:
    schema = {"type": "object", "required": ["summary"]}
    with (
        patch.object(runner_with_config, "_call_api_route", return_value={"extract": "grounded detail"}),
        patch.object(runner_with_config, "_call_mcp_route", return_value={"tools": []}),
        patch.object(runner_with_config, "_call_llm_route", return_value='```json\n{"summary":"grounded"}\n```'),
    ):
        first = runner_with_config.run_chain(
            "research_and_grounding_chain", "Summarize this", json_schema=schema
        )
    assert first["output"] == {"summary": "grounded"}

    with patch.object(runner_with_config, "_call_llm_route", side_effect=AssertionError("cache miss")):
        second = runner_with_config.run_chain(
            "research_and_grounding_chain", "Summarize this", json_schema=schema
        )
    assert second["cached"] is True
    assert second["output"] == {"summary": "grounded"}


def test_context_budget_and_chunking() -> None:
    from plugins.chunker import fit_context_window, split_text

    assert split_text("alpha beta gamma", 8) == ["alpha", "beta", "gamma"]
    result = fit_context_window("x" * 100, target_context_tokens=5)
    assert result["truncated"] is True
    assert len(result["text"]) <= 20


def test_production_routes_are_free_and_fallback_references_resolve() -> None:
    config = json.loads((PROJECT_ROOT / "routes.json").read_text(encoding="utf-8"))
    route_index = {
        route["id"]: route
        for category_routes in config["routes"].values()
        for route in category_routes
    }

    assert len(route_index) == sum(len(routes) for routes in config["routes"].values())
    for route in route_index.values():
        assert route["cost"] == 0
        assert route["free_only"] is True

    openrouter_routes = [
        route for route in config["routes"]["llm"] if route.get("provider") == "openrouter"
    ]
    assert len(openrouter_routes) >= 10
    assert all(route["status"] == "gated_terms_review" for route in openrouter_routes)
    assert all(
        route["model"] == "openrouter/free" or route["model"].endswith(":free")
        for route in openrouter_routes
    )

    expected_kinds = {"llm_group": "llm", "api_group": "api"}
    for chain in config["fallback_chains"].values():
        for step in chain["steps"]:
            if step.get("type") in {"plugin", "mcp"} and step.get("route_id"):
                assert step["route_id"] in route_index
            expected_kind = expected_kinds.get(step.get("type"))
            if expected_kind:
                assert step["route_ids"]
                assert all(
                    route_index[route_id]["kind"] == expected_kind
                    for route_id in step["route_ids"]
                )


@pytest.mark.parametrize(
    ("chain_name", "api_route_id", "api_params"),
    [
        (
            "scholarly_research_chain",
            "api_crossref_works",
            {"query": "machine learning", "rows": 3, "select": "DOI,title"},
        ),
        (
            "weather_briefing_chain",
            "api_open_meteo_weather",
            {"latitude": 52.52, "longitude": 13.41, "current": "temperature_2m"},
        ),
        (
            "location_lookup_chain",
            "api_open_meteo_geocoding",
            {"name": "Berlin", "count": 1, "language": "de"},
        ),
    ],
)
def test_added_api_chains_pass_parameters_and_synthesize(
    tmp_path: Path,
    chain_name: str,
    api_route_id: str,
    api_params: dict[str, Any],
) -> None:
    runner = FreeRouteHunterRunner(
        str(PROJECT_ROOT / "routes.json"), str(tmp_path / "cache.db")
    )
    with (
        patch.object(runner, "_call_api_route", return_value={"grounding": "sample data"}) as api_call,
        patch.object(runner, "_call_llm_route", return_value="Summary from grounded data") as llm_call,
    ):
        result = runner.run_chain(chain_name, "Summarize this result", api_params=api_params)

    assert result["output"] == "Summary from grounded data"
    api_call.assert_called_once()
    assert api_call.call_args.args[0]["id"] == api_route_id
    assert api_call.call_args.args[1] == api_params
    llm_call.assert_called_once()
    assert "sample data" in llm_call.call_args.args[1]
