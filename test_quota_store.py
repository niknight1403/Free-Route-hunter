import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from quota_store import QuotaStore


class QuotaStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "quota.db"
        self.store = QuotaStore(self.path)

    def test_parallel_reservations(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.store.reserve("provider", 3, now=1000), range(24)))
        self.assertEqual(sum(results), 3)

    def test_persistence_and_rolling_window(self):
        self.assertTrue(self.store.reserve("provider", 1, now=1000))
        second = QuotaStore(self.path)
        self.assertFalse(second.reserve("provider", 1, now=1059))
        self.assertTrue(second.reserve("provider", 1, now=1060))

    def test_daily_reserve(self):
        for i in range(8):
            self.assertTrue(self.store.reserve("provider", 20, 10, .2, now=1000+i*70))
        self.assertFalse(self.store.reserve("provider", 20, 10, .2, now=2000))
        self.assertTrue(self.store.reserve("provider", 20, 10, .2, now=87400))

    def test_cooldown_shared_and_not_shortened(self):
        self.store.cooldown("provider", 120, now=1000)
        second = QuotaStore(self.path)
        second.cooldown("provider", 10, now=1001)
        self.assertFalse(second.reserve("provider", 10, now=1119))
        self.assertTrue(second.reserve("other", 10, now=1119))
        self.assertTrue(second.reserve("provider", 10, now=1120))

    def test_snapshot_is_read_only_and_respects_rolling_window(self):
        self.assertTrue(self.store.reserve("provider", 3, 10, now=1000))
        self.store.cooldown("provider", 120, now=1000)
        first = self.store.snapshot([("provider", 3, 10)], now=1030)["provider"]
        self.assertEqual(first["rpmRemaining"], 2)
        self.assertEqual(first["rpdRemaining"], 7)
        self.assertEqual(first["cooldownSeconds"], 90)
        self.assertFalse(first["eligible"])
        self.assertEqual(first, self.store.snapshot([("provider", 3, 10)], now=1030)["provider"])
        later = self.store.snapshot([("provider", 3, 10)], now=87400)["provider"]
        self.assertEqual(later["rpdRemaining"], 8)
        self.assertTrue(later["eligible"])


if __name__ == "__main__":
    unittest.main()
