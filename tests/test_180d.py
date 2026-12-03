#!/usr/bin/env python3
"""180-day default window: limits, Binance-first backfill (labelled, never invented), short-history honesty. No network."""
import importlib.util, os, sys, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "web")]
import sources as S, tester  # noqa: E402

spec = importlib.util.spec_from_file_location("chronos_web", os.path.join(ROOT, "web", "app.py"))
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)

M15, DAY = 900_000, 86_400_000
END = 1_790_000_000_000 - 1_790_000_000_000 % DAY
MKT = dict(provider="binance", coin="BTCUSDT", market_id="binance|BTCUSDT", symbol="BTCUSDT")
NOBN = dict(MKT, coin="AAAUSDT", market_id="binance|AAAUSDT")


def path(t0, t1):
    out = {}
    for t in range(t0, t1, M15):
        p = 100 + 0.001 * ((t - END) // M15)
        out[t] = (t, p, p + .05, p - .05, p + .01)
    return out


class T(unittest.TestCase):
    def test_defaults_and_limits(self):
        self.assertEqual(tester.DEFAULT_DAYS, 180)
        self.assertEqual((web.MIN_DAYS, web.MAX_DAYS), (30, 180))
        base = dict(market="BTC", side="long", entry=100, tp=110, sl=95)
        with mock.patch.object(web, "resolve", return_value=MKT):
            self.assertEqual(web.parse_test_body(dict(base))["days"], 180)
            self.assertEqual(web.parse_test_body(dict(base, days=120))["days"], 120)
            with self.assertRaises(ValueError):
                web.parse_test_body(dict(base, days=181))
            with self.assertRaises(ValueError):
                web.parse_test_body(dict(base, days=29))

    def test_ui_defaults(self):
        h = open(os.path.join(ROOT, "web/static/index.html")).read()
        self.assertIn('id="days" type="range" min="30" max="180" step="1" value="180"', h)
        self.assertIn('<b id="days-v">180</b>', h)

    def test_library_allows_180(self):
        import library
        spec = dict(name="Window", setup_type="similar", side="long", markets=["binance|BTCUSDT"],
                    tf="1h", stop_pct=1, rr=2, days=180)
        _name, _desc, cleaned = library.validate_spec(spec)
        self.assertEqual(cleaned["days"], 180)
        _name, _desc, cleaned = library.validate_spec(dict(spec, days=None))
        self.assertEqual(cleaned["days"], 180)
        with self.assertRaises(ValueError):
            library.validate_spec(dict(spec, days=181))
        js = open(os.path.join(ROOT, "web/static/p3.js")).read()
        self.assertIn('$("le-days").value = sp.days || 180;', js)

    def test_binance_perp_first_no_bybit(self):
        out = S.backups_for(MKT, okx={"BTC-USDT-SWAP"}, bybit={"BTCUSDT"}, binance={"BTCUSDT"})
        self.assertEqual(out, [("binance", "BTCUSDT", 1.0), ("okx", "BTC-USDT-SWAP", 1.0), ("bybit", "BTCUSDT", 1.0)])
        # no Binance perp: Bybit/OKX fallback as before
        out = S.backups_for(NOBN, okx={"AAA-USDT-SWAP"}, bybit={"AAAUSDT"}, binance=set())
        self.assertEqual([s for s, _, _ in out], ["okx", "bybit"])
        # FX has no Binance perp: Bybit then Yahoo
        fx = dict(provider="veranta", coin="EURUSD", market_id="veranta|EURUSD", symbol="EURUSD")
        self.assertEqual([s for s, _, _ in S.backups_for(fx, binance={"EURUSDT"})][:2], ["bybit", "yahoo"])

    def test_labels_say_not_mfp(self):
        for k in ("binance", "bybit", "okx", "yahoo", "dukascopy", "hyperliquid"):
            self.assertIn("not MFP data", S.SOURCE_LABEL[k])
        self.assertNotIn("not MFP", S.SOURCE_LABEL["mfp"])

    def _load(self, mfp_days, bn_days):
        start = END - (180 + 14) * DAY
        mfp = path(END - mfp_days * DAY, END)
        bn = path(END - bn_days * DAY, END)

        def fake(src, sym, iv, s, e, refresh=False):
            return {t: b for t, b in (mfp if src == "mfp" else bn).items() if s <= t < e}
        with mock.patch.object(S, "cached_fetch", side_effect=fake), \
                mock.patch.object(S, "backups_for", return_value=[("binance", "BTCUSDT", 1.0)]):
            return S.load(MKT, "15m", start, END)

    def test_mfp_short_binance_fills_labelled(self):
        bars, prov = self._load(100, 400)
        self.assertGreaterEqual(prov["days_covered"], 193.9)
        srcs = [s["source"] for s in prov["segments"]]
        self.assertEqual(srcs[0].split(":")[0], "binance")
        self.assertTrue(any(s.startswith("mfp:") for s in srcs))
        self.assertIn("not MFP data", prov["segments"][0]["label"])
        ts = [b[0] for b in bars]
        self.assertEqual(ts, sorted(set(ts)))
        mfp = path(END - 100 * DAY, END)
        self.assertTrue(all(bars[i] == mfp[bars[i][0]] for i in range(len(bars)) if bars[i][0] in mfp))  # MFP bars win

    def test_short_history_not_extended(self):
        bars, prov = self._load(50, 70)  # nobody has 180 days: use what exists, invent nothing
        self.assertAlmostEqual(prov["days_covered"], 70.0, delta=0.1)
        self.assertEqual(len(bars), 70 * 96)
        self.assertEqual(len({b[0] for b in bars}), len(bars))

    def test_fetch_binance_paging_uses_futures(self):
        urls = []

        def fake_http(url, *a, **k):
            urls.append(url)
            import re
            s = int(re.search(r"startTime=(\d+)", url).group(1)); e = int(re.search(r"endTime=(\d+)", url).group(1))
            ts = list(range(s, min(e + 1, s + 1500 * M15), M15))
            return [[t, "1", "2", "0.5", "1.5", "0"] for t in ts]
        with mock.patch.object(S, "http", side_effect=fake_http), mock.patch.object(S.time, "sleep"):
            out = S.fetch_binance("BTCUSDT", "15m", END - 180 * DAY, END)
        self.assertEqual(len(out), 180 * 96)
        self.assertGreaterEqual(len(urls), 12)
        self.assertTrue(all(u.startswith("https://fapi.binance.com/fapi/") for u in urls))


if __name__ == "__main__":
    unittest.main()
