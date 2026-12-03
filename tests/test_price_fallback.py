"""Reference price uses the same backup candles as the tester when the MFP feed is down."""
import unittest
from unittest import mock

import sources
import web.app as webapp


def _market():
    return dict(market_id="binance|BTCUSDT", symbol="BTC", coin="BTCUSDT", provider="binance", default_venue=True)


class PriceFallback(unittest.TestCase):
    def setUp(self):
        webapp._price_cache.clear()
        self.c = webapp.app.test_client()

    def test_price_comes_from_backup_when_mfp_is_down(self):
        step = 900_000
        t = 1_796_326_200_000
        bars = [(t - step, 1, 1, 1, 51000.0), (t, 1, 1, 1, 51744.7)]
        prov = dict(segments=[dict(source="okx:BTC-USDT-SWAP", label="OKX perp (not MFP data)",
                                   from_ms=t - 3 * step, to_ms=t + step)])
        with mock.patch.object(webapp, "resolve", return_value=_market()), \
             mock.patch.object(sources, "load", return_value=(bars, prov)) as load:
            r = self.c.get("/api/price", query_string={"market": "binance|BTCUSDT"})
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body["price"], 51744.7)
        self.assertEqual(body["source_label"], "OKX perp (not MFP data)")
        self.assertIn("OKX perp (not MFP data)", body["note"])
        self.assertTrue(load.call_args.kwargs.get("use_backups"))

    def test_price_still_reports_busy_when_every_source_fails(self):
        with mock.patch.object(webapp, "resolve", return_value=_market()), \
             mock.patch.object(sources, "load", side_effect=sources.SourceBusy(sources.BUSY_MSG)):
            r = self.c.get("/api/price", query_string={"market": "binance|BTCUSDT"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["error"], sources.BUSY_MSG)


if __name__ == "__main__":
    unittest.main()
