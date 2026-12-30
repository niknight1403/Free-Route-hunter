"""Tests fuer Registry-Validierung und Routing-Score."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from omnimesh.errors import RouteConfigError
from omnimesh.registry import RouteRegistry, parse_route
from omnimesh.scoring import RouteStats, rank_routes, score_route

from .helpers import make_registry, make_route

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "omnimesh" / "routes.example.json"
SCHEMA = ROOT / "omnimesh" / "routes.schema.json"


class TestRegistryValidation(unittest.TestCase):
    def test_valid_registry(self) -> None:
        registry = make_registry(make_route("r1"), make_route("r2", priority=5))
        self.assertEqual(len(registry), 2)
        self.assertEqual(registry.ids(), ["r2", "r1"])

    def test_missing_kind(self) -> None:
        raw = make_route("r1")
        raw.pop("kind")
        with self.assertRaises(RouteConfigError):
            parse_route(raw)

    def test_unknown_kind(self) -> None:
        with self.assertRaises(RouteConfigError):
            parse_route(make_route("r1", kind="quantum_cloud"))

    def test_missing_endpoint_env_for_http_kind(self) -> None:
        raw = make_route("r1")
        raw.pop("endpoint_env")
        with self.assertRaises(RouteConfigError):
            parse_route(raw)

    def test_mcp_stdio_requires_command(self) -> None:
        with self.assertRaises(RouteConfigError):
            parse_route(
                make_route(
                    "mcp1",
                    kind="mcp_stdio_or_http",
                    transport="stdio",
                    endpoint_env="MCP1_URL",
                    command=[],
                )
            )

    def test_duplicate_ids_rejected(self) -> None:
        with self.assertRaises(RouteConfigError):
            make_registry(make_route("r1"), make_route("r1"))

    def test_bad_concurrency(self) -> None:
        with self.assertRaises(RouteConfigError):
            parse_route(make_route("r1", max_concurrency=0))
        with self.assertRaises(RouteConfigError):
            parse_route(make_route("r1", max_concurrency=True))

    def test_bad_cost_tier(self) -> None:
        with self.assertRaises(RouteConfigError):
            parse_route(make_route("r1", cost_tier="cheap"))

    def test_bad_trust_level(self) -> None:
        with self.assertRaises(RouteConfigError):
            parse_route(make_route("r1", trust_level="trust_me"))

    def test_missing_trust_level_is_rejected(self) -> None:
        raw = make_route("r1")
        raw.pop("trust_level")
        with self.assertRaises(RouteConfigError):
            parse_route(raw)

    def test_load_enforces_route_schema(self) -> None:
        document = {"version": 1, "routes": [make_route("r1")]}
        document["routes"][0].pop("trust_level")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "routes.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RouteConfigError, "violates schema"):
                RouteRegistry.load(path)

    def test_load_rejects_unknown_top_level_schema_fields(self) -> None:
        document = {"version": 1, "routes": [make_route("r1")], "trusted": True}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "routes.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RouteConfigError, "unknown field"):
                RouteRegistry.load(path)

    def test_tool_route_requires_explicit_allowlist(self) -> None:
        with self.assertRaisesRegex(RouteConfigError, "allowed_tools"):
            parse_route(make_route("tool", kind="tool_runner", capabilities=["tool"]))

    def test_read_only_tools_must_be_allowlisted(self) -> None:
        with self.assertRaisesRegex(RouteConfigError, "subset of allowed_tools"):
            parse_route(
                make_route(
                    "tool",
                    kind="tool_runner",
                    capabilities=["tool"],
                    allowed_tools=["read_file"],
                    read_only_tools=["delete_file"],
                )
            )

    def test_from_dict_with_routes_key(self) -> None:
        registry = RouteRegistry.from_dict({"routes": [make_route("r1")]})
        self.assertEqual(registry.ids(), ["r1"])

    def test_example_file_loads(self) -> None:
        registry = RouteRegistry.load(EXAMPLE)
        self.assertEqual(len(registry), 8)
        kinds = {route.kind for route in registry}
        self.assertEqual(
            kinds,
            {
                "llm_api",
                "ollama_remote",
                "ollama_local",
                "mcp_stdio_or_http",
                "tool_runner",
                "gpu_worker",
            },
        )
        self.assertTrue(registry["community-gpu"].is_quarantined_trust)

    def test_schema_file_declares_all_kinds(self) -> None:
        document = json.loads(SCHEMA.read_text(encoding="utf-8"))
        kinds = document["$defs"]["route"]["properties"]["kind"]["enum"]
        self.assertEqual(len(kinds), 6)
        self.assertIn("gpu_worker", kinds)

    def test_to_list_roundtrip(self) -> None:
        registry = make_registry(make_route("r1"))
        again = RouteRegistry.from_list(registry.to_list())
        self.assertEqual(again.ids(), registry.ids())
        self.assertEqual(again["r1"].capabilities, registry["r1"].capabilities)

    def test_capability_selection(self) -> None:
        registry = make_registry(
            make_route("gen", capabilities=["generate"]),
            make_route(
                "tool", kind="tool_runner", capabilities=["tool"], allowed_tools=["lint"]
            ),
        )
        self.assertEqual([route.id for route in registry.select("tool")], ["tool"])
        self.assertEqual(len(registry.select(None)), 2)


class TestScoring(unittest.TestCase):
    def test_cost_tier_prefers_free(self) -> None:
        free = parse_route(make_route("free", cost_tier="free"))
        credits = parse_route(make_route("credits", cost_tier="credits"))
        self.assertGreater(score_route(free).total, score_route(credits).total)

    def test_untrusted_is_penalized(self) -> None:
        trusted = parse_route(make_route("trusted"))
        untrusted = parse_route(make_route("untrusted", trust_level="untrusted_quarantine"))
        self.assertGreater(score_route(trusted).total, score_route(untrusted).total)

    def test_capability_match_partial(self) -> None:
        route = parse_route(make_route("r1", capabilities=["generate"]))
        full = score_route(route, required_capabilities=("generate",))
        partial = score_route(route, required_capabilities=("generate", "verify"))
        self.assertGreater(full.total, partial.total)
        self.assertEqual(partial.components["capability"], 0.5)

    def test_latency_and_reliability_move_the_score(self) -> None:
        route = parse_route(make_route("r1"))
        fast = RouteStats(calls=10, successes=10, latency_ema_ms=100.0)
        slow = RouteStats(calls=10, successes=2, latency_ema_ms=9_000.0)
        self.assertGreater(score_route(route, fast).total, score_route(route, slow).total)

    def test_token_budget_exhausted_blocks(self) -> None:
        route = parse_route(make_route("r1"))
        breakdown = score_route(route, token_budget=0)
        self.assertTrue(breakdown.blocked)
        self.assertEqual(breakdown.reason, "token_budget_exhausted")

    def test_trusted_only_blocks_untrusted(self) -> None:
        route = parse_route(make_route("r1", trust_level="untrusted_quarantine"))
        breakdown = score_route(route, trusted_only=True)
        self.assertTrue(breakdown.blocked)
        self.assertEqual(breakdown.reason, "trusted_only")

    def test_rank_puts_blocked_last(self) -> None:
        registry = make_registry(
            make_route("blocked", priority=1),
            make_route("open", priority=50),
        )
        ranked = rank_routes(
            list(registry),
            {},
            blocked={"blocked": "breaker_open"},
        )
        self.assertEqual(ranked[0][0].id, "open")
        self.assertTrue(ranked[-1][1].blocked)


if __name__ == "__main__":
    unittest.main()
