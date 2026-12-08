import os, sys, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sources  # noqa: E402


class DukascopyBudget(unittest.TestCase):
    def test_defaults_keep_a_slow_dukascopy_inside_the_backtest_timeout(self):
        self.assertLessEqual(sources.DUKA_BUDGET_S, 30)
        # worst case for one uncached day: every try times out, plus the backoff sleeps between tries
        worst_day = sources.DUKA_TRIES * sources.DUKA_TIMEOUT_S + sum(min(8, 0.7 * 2 ** i) for i in range(sources.DUKA_TRIES))
        self.assertLess(sources.DUKA_BUDGET_S + worst_day, 120)

    def test_day_fetch_uses_short_tries(self):
        seen = {}

        def fake_http(url, data=None, tries=5, timeout=30, raw=False):
            seen.update(tries=tries, timeout=timeout)
            return b""

        with mock.patch.object(sources, "http", fake_http), \
                mock.patch.object(sources, "_write_cache", lambda *a, **k: None), \
                mock.patch("builtins.open", side_effect=OSError):
            sources._duka_day("EURUSD", 1788000000000 - 1788000000000 % sources.DAY)
        self.assertEqual(seen["tries"], sources.DUKA_TRIES)
        self.assertEqual(seen["timeout"], sources.DUKA_TIMEOUT_S)


if __name__ == "__main__":
    unittest.main()
