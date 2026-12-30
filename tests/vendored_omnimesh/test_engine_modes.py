"""Tests fuer die vier Ausfuehrungsmodi."""

from __future__ import annotations

import unittest

from omnimesh.engine import Engine, RouteFailure
from omnimesh.models import MeshRequest
from omnimesh.transport import ScriptedReply, ScriptedTransport

from .helpers import make_config, make_registry, make_route, run


class TestCascade(unittest.TestCase):
    def test_single_route_success(self) -> None:
        registry = make_registry(make_route("r1"))
        transport = ScriptedTransport({"r1": [ScriptedReply(body={"text": "hello"})]})
        engine = Engine(registry, make_config(registry), transport)
        result = run(engine.run_cascade(MeshRequest(task_id="t1", prompt="hi", capability="generate")))
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "hello")
        self.assertEqual(result.route_ids, ["r1"])
        self.assertEqual(len(result.attempts), 1)

    def test_failover_to_second_route(self) -> None:
        registry = make_registry(make_route("r1", priority=1), make_route("r2", priority=2))
        transport = ScriptedTransport(
            {"r1": [ScriptedReply(status=500)], "r2": [ScriptedReply(body={"text": "ok"})]}
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(engine.run_cascade(MeshRequest(task_id="t1", prompt="hi", capability="generate")))
        self.assertTrue(result.ok)
        self.assertEqual(result.route_ids, ["r2"])
        self.assertEqual([attempt.route_id for attempt in result.attempts], ["r1", "r2"])
        self.assertFalse(result.attempts[0].ok)

    def test_all_routes_failing(self) -> None:
        registry = make_registry(make_route("r1", priority=1), make_route("r2", priority=2))
        transport = ScriptedTransport(
            {"r1": [ScriptedReply(status=500)], "r2": [ScriptedReply(status=503)]}
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(engine.run_cascade(MeshRequest(task_id="t1", prompt="hi", capability="generate")))
        self.assertFalse(result.ok)
        self.assertIn("all_routes_failed", result.error or "")

    def test_dry_run_makes_no_calls(self) -> None:
        registry = make_registry(make_route("r1", priority=1), make_route("r2", priority=2))
        transport = ScriptedTransport({})
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_cascade(
                MeshRequest(task_id="t1", prompt="hi", capability="generate"), dry_run=True
            )
        )
        self.assertTrue(result.dry_run)
        self.assertEqual(len(result.plan), 2)
        self.assertEqual(transport.calls, [])

    def test_unknown_capability_has_no_candidates(self) -> None:
        registry = make_registry(make_route("r1"))
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        result = run(
            engine.run_cascade(MeshRequest(task_id="t1", prompt="hi", capability="nope"))
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_candidates")

    def test_untrusted_write_capability_is_blocked_before_transport(self) -> None:
        registry = make_registry(
            make_route(
                "writer",
                capabilities=["deploy"],
                trust_level="untrusted_quarantine",
            )
        )
        config = make_config(registry, allow_untrusted_runners=True)
        transport = ScriptedTransport({})
        engine = Engine(registry, config, transport)
        result = run(
            engine.run_cascade(MeshRequest(task_id="t1", prompt="ship", capability="deploy"))
        )
        self.assertFalse(result.ok)
        self.assertIn("untrusted", result.error or "")
        self.assertEqual(transport.calls, [])

    def test_direct_dispatch_rechecks_capability_policy(self) -> None:
        registry = make_registry(
            make_route("runner", trust_level="untrusted_quarantine")
        )
        engine = Engine(
            registry,
            make_config(registry, allow_untrusted_runners=True),
            ScriptedTransport({}),
        )
        with self.assertRaises(RouteFailure):
            run(
                engine._call(
                    registry["runner"],
                    MeshRequest(task_id="t1", capability="deploy"),
                    [],
                )
            )

    def test_priority_is_tie_break(self) -> None:
        registry = make_registry(make_route("later", priority=90), make_route("first", priority=1))
        transport = ScriptedTransport(
            {
                "first": [ScriptedReply(body={"text": "a"})],
                "later": [ScriptedReply(body={"text": "b"})],
            }
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(engine.run_cascade(MeshRequest(task_id="t1", prompt="hi", capability="generate")))
        self.assertEqual(result.route_ids, ["first"])


class TestFanOut(unittest.TestCase):
    def _text(self, size: int = 2_500) -> str:
        return "A" * size

    def test_map_reduce_over_chunks(self) -> None:
        registry = make_registry(make_route("r1", max_concurrency=2))
        transport = ScriptedTransport(
            {
                "r1": [
                    ScriptedReply(body={"text": "part-1"}),
                    ScriptedReply(body={"text": "part-2"}),
                    ScriptedReply(body={"text": "part-3"}),
                ]
            }
        )
        config = make_config(registry, max_chunk_chars=1_000, chunk_overlap_chars=0)
        engine = Engine(registry, config, transport)
        result = run(
            engine.run_fan_out(MeshRequest(task_id="t1", prompt=self._text(), capability="generate"))
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.data["chunks"], 3)
        self.assertEqual(result.data["partials"], 3)
        self.assertEqual(result.data["reduced_by"], "local")
        self.assertIn("part-1", result.output)
        self.assertIn("Partial 1/3", result.output)

    def test_reduce_via_trusted_route(self) -> None:
        registry = make_registry(
            make_route("r1", max_concurrency=2),
            make_route("reducer", capabilities=["verify"], priority=50),
        )
        transport = ScriptedTransport(
            {
                "r1": [ScriptedReply(body={"text": "p1"}), ScriptedReply(body={"text": "p2"})],
                "reducer": [ScriptedReply(body={"text": "MERGED"})],
            }
        )
        config = make_config(registry, max_chunk_chars=1_500, chunk_overlap_chars=0)
        engine = Engine(registry, config, transport)
        result = run(
            engine.run_fan_out(
                MeshRequest(
                    task_id="t1",
                    prompt=self._text(2_000),
                    capability="generate",
                    metadata={"reduce_route_id": "reducer"},
                )
            )
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "MERGED")
        self.assertEqual(result.data["reduced_by"], "reducer")

    def test_chunk_failover_to_alternative_route(self) -> None:
        registry = make_registry(
            make_route("r1", priority=1, max_concurrency=1),
            make_route("r2", priority=2, max_concurrency=2),
        )
        transport = ScriptedTransport(
            {
                "r1": [ScriptedReply(status=500), ScriptedReply(status=500)],
                "r2": [
                    ScriptedReply(body={"text": "fallback-1"}),
                    ScriptedReply(body={"text": "fallback-2"}),
                ],
            }
        )
        config = make_config(registry, max_chunk_chars=1_000, chunk_overlap_chars=0)
        engine = Engine(registry, config, transport)
        result = run(
            engine.run_fan_out(MeshRequest(task_id="t1", prompt=self._text(2_000), capability="generate"))
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.data["partials"], 2)
        self.assertEqual(transport.calls_for("r2"), 2)

    def test_dry_run_plan_assigns_chunks(self) -> None:
        registry = make_registry(make_route("r1", max_concurrency=2))
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        result = run(
            engine.run_fan_out(
                MeshRequest(task_id="t1", prompt=self._text(), capability="generate"), dry_run=True
            )
        )
        self.assertTrue(result.dry_run)
        self.assertEqual(result.data["chunks"], 3)
        assigned = result.plan[0]["assigned_chunks"]
        self.assertEqual(assigned, [0, 1, 2])

    def test_empty_prompt_is_ok(self) -> None:
        registry = make_registry(make_route("r1"))
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        result = run(engine.run_fan_out(MeshRequest(task_id="t1", prompt="", capability="generate")))
        self.assertTrue(result.ok)
        self.assertEqual(result.data["chunks"], 0)


class TestEnsemble(unittest.TestCase):
    def _registry(self):
        return make_registry(
            make_route("a", priority=1),
            make_route("b", priority=2),
            make_route("judge", capabilities=["verify", "judge"], priority=5),
        )

    def test_local_verifier_prefers_schema_match(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport(
            {
                "a": [ScriptedReply(body={"text": "loose"})],
                "b": [ScriptedReply(body={"summary": "structured"})],
            }
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_ensemble(
                MeshRequest(
                    task_id="t1",
                    prompt="hi",
                    capability="generate",
                    metadata={"required_keys": ["summary"]},
                )
            )
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.verifier["strategy"], "local")
        self.assertEqual(result.verifier["selected"], 1)
        self.assertEqual(result.output, "structured")

    def test_judge_route_decides(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport(
            {
                "a": [ScriptedReply(body={"text": "candidate-a"})],
                "b": [ScriptedReply(body={"text": "candidate-b"})],
                "judge": [
                    ScriptedReply(body={"best_index": 1, "score": 0.91, "reason": "klarer"})
                ],
            }
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_ensemble(
                MeshRequest(
                    task_id="t1",
                    prompt="hi",
                    capability="generate",
                    metadata={"judge_route_id": "judge"},
                )
            )
        )
        self.assertEqual(result.verifier["strategy"], "judge")
        self.assertEqual(result.output, "candidate-b")
        self.assertEqual(result.verifier["score"], 0.91)

    def test_judge_falls_back_to_local_on_broken_json(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport(
            {
                "a": [ScriptedReply(body={"text": "a"})],
                "b": [ScriptedReply(body={"text": "b"})],
                "judge": [ScriptedReply(body={"unexpected": True})],
            }
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_ensemble(
                MeshRequest(
                    task_id="t1",
                    prompt="hi",
                    capability="generate",
                    metadata={"judge_route_id": "judge"},
                )
            )
        )
        self.assertEqual(result.verifier["strategy"], "local")

    def test_degraded_ensemble_single_candidate(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport(
            {"a": [ScriptedReply(status=500)], "b": [ScriptedReply(body={"text": "only"})]}
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_ensemble(MeshRequest(task_id="t1", prompt="hi", capability="generate"))
        )
        self.assertTrue(result.ok)
        self.assertIn("ensemble_degraded_single_candidate", result.warnings)
        self.assertEqual(result.output, "only")

    def test_all_candidates_failing(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport(
            {"a": [ScriptedReply(status=500)], "b": [ScriptedReply(status=500)]}
        )
        engine = Engine(registry, make_config(registry), transport)
        result = run(
            engine.run_ensemble(MeshRequest(task_id="t1", prompt="hi", capability="generate"))
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "all_candidates_failed")


class TestToolMesh(unittest.TestCase):
    def _registry(self):
        return make_registry(
            make_route(
                "tools",
                kind="tool_runner",
                capabilities=["tool"],
                allowed_tools=["lint"],
            )
        )

    def test_deduplicates_identical_calls(self) -> None:
        registry = self._registry()
        transport = ScriptedTransport({"tools": [ScriptedReply(body={"ok": True, "result": "clean"})]})
        engine = Engine(registry, make_config(registry), transport)
        calls = [
            {"tool": "lint", "arguments": {"path": "a.py"}},
            {"tool": "lint", "arguments": {"path": "a.py"}},
        ]
        result = run(engine.run_tool_mesh(calls))
        self.assertTrue(result.ok)
        self.assertEqual(result.data["calls"], 1)
        self.assertEqual(result.data["duplicates"], 1)
        self.assertEqual(transport.calls_for("tools"), 1)

    def test_tool_outside_allowlist_is_rejected(self) -> None:
        registry = self._registry()
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        result = run(engine.run_tool_mesh([{"tool": "deploy", "arguments": {}}]))
        self.assertFalse(result.ok)
        self.assertEqual(result.data["results"][0]["error"], "no_eligible_route")

    def test_untrusted_route_cannot_run_write_tools(self) -> None:
        registry = make_registry(
            make_route(
                "gpu",
                kind="gpu_worker",
                capabilities=["tool"],
                allowed_tools=["lint"],
                trust_level="untrusted_quarantine",
            )
        )
        config = make_config(registry, allow_untrusted_runners=True)
        engine = Engine(registry, config, ScriptedTransport({}))
        result = run(engine.run_tool_mesh([{"tool": "lint", "arguments": {}, "read_only": True}]))
        self.assertFalse(result.ok)
        self.assertEqual(
            result.data["results"][0]["error"], "untrusted_route_requires_read_only"
        )

    def test_tool_read_only_policy_comes_from_route_not_request(self) -> None:
        registry = make_registry(
            make_route(
                "reader",
                kind="gpu_worker",
                capabilities=["tool"],
                allowed_tools=["lint"],
                read_only_tools=["lint"],
                trust_level="untrusted_quarantine",
            )
        )
        config = make_config(registry, allow_untrusted_runners=True)
        transport = ScriptedTransport({"reader": [ScriptedReply(body={"ok": True})]})
        engine = Engine(registry, config, transport)
        result = run(
            engine.run_tool_mesh(
                [{"tool": "lint", "arguments": {}, "read_only": False}]
            )
        )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(transport.calls_for("reader"), 1)

    def test_dry_run_lists_plan(self) -> None:
        registry = self._registry()
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        result = run(engine.run_tool_mesh([{"tool": "lint", "arguments": {}}], dry_run=True))
        self.assertTrue(result.dry_run)
        self.assertEqual(result.data["calls"], 1)
        self.assertEqual(len(result.plan), 1)


if __name__ == "__main__":
    unittest.main()


class TestToolMeshConcurrency(unittest.TestCase):
    def test_tool_calls_run_in_parallel(self) -> None:
        import asyncio

        from omnimesh.models import RawResponse

        class _Probe:
            def __init__(self) -> None:
                self.active = 0
                self.peak = 0

            async def execute(self, route, spec, timeout_ms):  # noqa: ANN001
                self.active += 1
                self.peak = max(self.peak, self.active)
                await asyncio.sleep(0.01)
                self.active -= 1
                return RawResponse(status=200, body=b'{"ok": true, "result": {}}', latency_ms=1.0)

        registry = make_registry(
            make_route(
                "tools",
                kind="tool_runner",
                capabilities=["tool"],
                allowed_tools=["lint", "test"],
                max_concurrency=2,
            )
        )
        probe = _Probe()
        engine = Engine(registry, make_config(registry), probe)
        result = run(
            engine.run_tool_mesh(
                [
                    {"tool": "lint", "arguments": {"path": "a.py"}},
                    {"tool": "test", "arguments": {"suite": "unit"}},
                ]
            )
        )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(probe.peak, 2)


class TestVerifierGate(unittest.TestCase):
    def test_gate_rejects_candidate_without_marker(self) -> None:
        registry = make_registry(make_route("a", priority=1), make_route("b", priority=2))
        transport = ScriptedTransport(
            {
                "a": [ScriptedReply(body={"text": "unbrauchbar"})],
                "b": [ScriptedReply(body={"text": "OK: brauchbar"})],
            }
        )

        def gate(text: str, _data):
            return ("OK:" in text, "marker_missing")

        engine = Engine(registry, make_config(registry), transport, verifier_gate=gate)
        result = run(
            engine.run_ensemble(MeshRequest(task_id="t1", prompt="hi", capability="generate"))
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "OK: brauchbar")
        self.assertEqual(result.verifier["selected"], 1)

    def test_broken_gate_does_not_crash_the_run(self) -> None:
        registry = make_registry(make_route("a"))
        transport = ScriptedTransport({"a": [ScriptedReply(body={"text": "x"})]})

        def gate(_text: str, _data):
            raise RuntimeError("lint down")

        engine = Engine(registry, make_config(registry), transport, verifier_gate=gate)
        result = run(
            engine.run_ensemble(MeshRequest(task_id="t1", prompt="hi", capability="generate"))
        )
        self.assertTrue(result.ok)
        self.assertIn("gate_error", " ".join(result.verifier["scores"][0]["reasons"]))
