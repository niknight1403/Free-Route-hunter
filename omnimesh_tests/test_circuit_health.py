"""Tests fuer Circuit Breaker und Health-Prober."""

from __future__ import annotations

import unittest

from omnimesh.circuit import BreakerConfig, BreakerState, CircuitBreaker
from omnimesh.health import HealthProber
from omnimesh.transport import ScriptedReply, ScriptedTransport

from .helpers import FakeClock, make_config, make_registry, make_route, run


class TestCircuitBreaker(unittest.TestCase):
    def test_full_state_machine(self) -> None:
        breaker = CircuitBreaker(BreakerConfig(failure_threshold=2, recovery_timeout_s=5.0))
        clock = FakeClock()
        self.assertEqual(breaker.state("r1", clock.now()), BreakerState.CLOSED)
        self.assertTrue(breaker.allow("r1", clock.now()))

        breaker.record_failure("r1", clock.now())
        self.assertEqual(breaker.state("r1", clock.now()), BreakerState.CLOSED)
        breaker.record_failure("r1", clock.now())
        self.assertEqual(breaker.state("r1", clock.now()), BreakerState.OPEN)
        self.assertFalse(breaker.allow("r1", clock.now()))

        clock.advance(6.0)
        self.assertEqual(breaker.state("r1", clock.now()), BreakerState.HALF_OPEN)
        self.assertTrue(breaker.allow("r1", clock.now()))
        self.assertFalse(breaker.allow("r1", clock.now()))

        breaker.record_success("r1")
        self.assertEqual(breaker.state("r1", clock.now()), BreakerState.CLOSED)

    def test_quarantine_is_sticky(self) -> None:
        breaker = CircuitBreaker(BreakerConfig(violation_threshold=1))
        self.assertEqual(breaker.record_violation("gpu"), BreakerState.QUARANTINED)
        breaker.record_success("gpu")
        self.assertEqual(breaker.state("gpu"), BreakerState.QUARANTINED)

    def test_reset(self) -> None:
        breaker = CircuitBreaker(BreakerConfig(violation_threshold=1))
        breaker.record_violation("gpu")
        breaker.reset("gpu")
        self.assertEqual(breaker.state("gpu"), BreakerState.CLOSED)

    def test_snapshot(self) -> None:
        breaker = CircuitBreaker()
        breaker.record_failure("r1", 0.0)
        snapshot = breaker.snapshot(0.0)
        self.assertEqual(snapshot["r1"]["state"], "closed")
        self.assertEqual(snapshot["r1"]["consecutive_failures"], 1)


class TestHealthProber(unittest.TestCase):
    def _prober(self, replies, **route_overrides):
        registry = make_registry(make_route("r1", **route_overrides))
        transport = ScriptedTransport({"r1": replies})
        return HealthProber(registry, make_config(registry), transport), transport

    def test_healthy_route(self) -> None:
        prober, _ = self._prober([ScriptedReply(status=200, body={"ok": True})])
        results = run(prober.probe_all())
        self.assertTrue(results["r1"].ok)
        self.assertEqual(results["r1"].status, 200)

    def test_auth_error_is_unhealthy(self) -> None:
        prober, _ = self._prober([ScriptedReply(status=401, body={})])
        results = run(prober.probe_all())
        self.assertFalse(results["r1"].ok)
        self.assertEqual(results["r1"].error, "auth_error")

    def test_rate_limit_reports_retry_after(self) -> None:
        prober, _ = self._prober(
            [ScriptedReply(status=429, headers={"Retry-After": "7"}, body={})]
        )
        results = run(prober.probe_all())
        self.assertFalse(results["r1"].ok)
        self.assertEqual(results["r1"].error, "rate_limited")
        self.assertEqual(results["r1"].retry_after_s, 7.0)

    def test_method_not_allowed_counts_as_reachable(self) -> None:
        prober, _ = self._prober([ScriptedReply(status=405, body={})])
        results = run(prober.probe_all())
        self.assertTrue(results["r1"].ok)
        self.assertEqual(results["r1"].note, "reachable_method_not_allowed")

    def test_transport_error(self) -> None:
        prober, _ = self._prober([ScriptedReply(error="connection reset")])
        results = run(prober.probe_all())
        self.assertFalse(results["r1"].ok)
        self.assertIn("transport", results["r1"].error or "")

    def test_missing_endpoint_env(self) -> None:
        registry = make_registry(make_route("r1"))
        prober = HealthProber(registry, make_config(registry, environment={}), ScriptedTransport({}))
        results = run(prober.probe_all())
        self.assertFalse(results["r1"].ok)
        self.assertIn("config", results["r1"].error or "")

    def test_probe_all_handles_multiple_routes(self) -> None:
        registry = make_registry(make_route("r1", priority=1), make_route("r2", priority=2))
        transport = ScriptedTransport(
            {"r1": [ScriptedReply(status=200, body={})], "r2": [ScriptedReply(status=503, body={})]}
        )
        prober = HealthProber(registry, make_config(registry), transport)
        results = run(prober.probe_all())
        self.assertEqual(len(results), 2)
        self.assertTrue(results["r1"].ok)
        self.assertFalse(results["r2"].ok)


if __name__ == "__main__":
    unittest.main()
