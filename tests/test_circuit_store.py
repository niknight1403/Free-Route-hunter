import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from circuit_store import CircuitStore


class CircuitStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.db"
        self.store = CircuitStore(self.path)
        self.jitter = patch("circuit_store.random.uniform", return_value=1.0)
        self.jitter.start()
        self.addCleanup(self.jitter.stop)

    def test_threshold_persistence_and_recovery(self):
        for ts in (1000, 1001, 1002):
            ticket = self.store.admit("route", now=ts)
            self.assertIsNotNone(ticket)
            self.store.complete("route", ticket, False, 599, now=ts)
        second = CircuitStore(self.path)
        self.assertIsNone(second.admit("route", now=1121))
        probe = second.admit("route", now=1122)
        self.assertTrue(probe[1])
        second.complete("route", probe, True, now=1123)
        self.assertEqual(second.admit("route", now=1124)[1], "")

    def test_single_half_open_probe_across_instances(self):
        ticket = self.store.admit("route", now=1000)
        self.store.complete("route", ticket, False, 503, now=1000)
        stores = [CircuitStore(self.path) for _ in range(12)]
        with ThreadPoolExecutor(max_workers=12) as pool:
            tickets = list(pool.map(lambda s: s.admit("route", now=1020), stores))
        self.assertEqual(sum(t is not None for t in tickets), 1)

    def test_failed_probe_doubles_cooldown(self):
        ticket = self.store.admit("route", now=1000)
        self.store.complete("route", ticket, False, 503, now=1000)
        probe = self.store.admit("route", now=1020)
        self.store.complete("route", probe, False, 503, now=1020)
        self.assertIsNone(self.store.admit("route", now=1059))
        self.assertIsNotNone(self.store.admit("route", now=1060))

    def test_late_success_cannot_clear_new_quarantine(self):
        old = self.store.admit("route", now=1000)
        other = self.store.admit("route", now=1000)
        self.store.complete("route", other, False, 429, retry_after=180, now=1001)
        self.store.complete("route", old, True, now=1002)
        self.assertIsNone(self.store.admit("route", now=1180))
        self.assertIsNotNone(self.store.admit("route", now=1181))

    def test_expired_probe_and_abandon(self):
        ticket = self.store.admit("route", now=1000)
        self.store.complete("route", ticket, False, 503, now=1000)
        old = self.store.admit("route", now=1020)
        self.assertIsNone(self.store.admit("route", now=1319))
        new = self.store.admit("route", now=1320)
        self.assertNotEqual(old, new)
        self.store.complete("route", old, True, now=1321)
        self.assertIsNone(self.store.admit("route", now=1322))
        self.store.abandon("route", new)
        self.assertIsNotNone(self.store.admit("route", now=1323))


if __name__ == "__main__":
    unittest.main()
