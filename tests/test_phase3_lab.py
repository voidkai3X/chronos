#!/usr/bin/env python3
"""Phase 3 Strategy Lab tests (offline, synthetic candles): every builder detector is causal (the value at candle i
uses only candles up to i), textbook indicator values, AND/OR logic, the rising-edge signal rule, the time split
does not leak later candles, the discovery combination cap and multiple-testing bar, and the library/API wiring.
Run: python3 -m unittest tests.test_phase3_lab
"""
import importlib.util, json, os, random, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import builder as B  # noqa: E402
import strategies as R  # noqa: E402
import strategy_lab as SL  # noqa: E402
import tester as T  # noqa: E402

M15, H1 = T.STEP["15m"], T.STEP["1h"]
T0 = 1_780_000_000_000 - 1_780_000_000_000 % T.STEP["1d"]


def walk(n=6000, seed=7, step=M15, drift=0.0):
    """Deterministic random-walk 15m candles with regime changes (trends and chop) so every detector fires."""
    rnd = random.Random(seed)
    out, p = [], 100.0
    for i in range(n):
        regime = (i // 700) % 3
        mu = (0.0009 if regime == 0 else -0.0009 if regime == 1 else 0.0) + drift
        o = p
        c = max(1.0, o * (1 + mu + rnd.gauss(0, 0.004)))
        h = max(o, c) * (1 + abs(rnd.gauss(0, 0.002)))
        l = min(o, c) * (1 - abs(rnd.gauss(0, 0.002)))
        out.append((T0 + i * step, o, h, l, c))
        p = c
    return out


def setup_bars(base, step=H1):
    bars = T.complete_bars(T.resample(base, step), step, M15)
    return bars, T.atr_series(bars)


BASE = walk()
BARS, ATR = setup_bars(BASE)


def cond(cid, **params):
    return B.clean_condition(dict(id=cid, params=params))


class TestCausality(unittest.TestCase):
    """A value at candle i must not change when the candles after i are removed."""

    def check(self, c, sgn):
        full = B.evaluate(c, BARS, ATR, sgn, H1, base=BASE)
        self.assertEqual(len(full), len(BARS))
        self.assertTrue(any(full), f"{c['id']} never fired on the test candles; the test would prove nothing")
        for k in (150, 400, 777, 1100, len(BARS) - 2):
            cut_t = BARS[k][0] + H1
            base_k = [b for b in BASE if b[0] < cut_t]
            bars_k, atr_k = setup_bars(base_k)
            self.assertEqual(len(bars_k), k + 1)
            part = B.evaluate(c, bars_k, atr_k, sgn, H1, base=base_k)
            self.assertEqual(part, full[:k + 1], f"{c['id']} (sgn {sgn}) changed at or before candle {k} when later candles were removed")

    def test_every_catalogue_condition_is_causal(self):
        for cid in B.CATALOGUE:
            for sgn in (1, -1):
                with self.subTest(cid=cid, sgn=sgn):
                    self.check(cond(cid), sgn)

    def test_htf_trend_requiring_a_trending_market_is_causal(self):
        self.check(cond("htf_trend", need_trending=1), 1)

    def test_signals_are_causal(self):
        spec = B.clean_spec(dict(join="and", items=[dict(id="supertrend_dir"), dict(id="rsi_cross", params=dict(level=40))]))
        full = B.signals(BARS, ATR, spec, 1, H1, base=BASE)
        self.assertTrue(full)
        k = 900
        base_k = [b for b in BASE if b[0] < BARS[k][0] + H1]
        bars_k, atr_k = setup_bars(base_k)
        part = B.signals(bars_k, atr_k, spec, 1, H1, base=base_k)
        self.assertEqual(part, [s for s in full if s[0] <= k])


class TestIndicators(unittest.TestCase):
    def test_rsi_textbook(self):
        up = [float(i) for i in range(1, 40)]
        self.assertEqual(B.rsi_series(up, 14)[20], 100.0)
        self.assertIsNone(B.rsi_series(up, 14)[13])
        # independent Wilder RSI
        rnd = random.Random(3)
        c = [100.0]
        for _ in range(200):
            c.append(c[-1] + rnd.gauss(0, 1))
        n = 14
        d = [c[i] - c[i - 1] for i in range(1, len(c))]
        ag = sum(max(x, 0) for x in d[:n]) / n
        al = sum(max(-x, 0) for x in d[:n]) / n
        exp = {n: 100 - 100 / (1 + ag / al)}
        for i in range(n + 1, len(c)):
            x = d[i - 1]
            ag, al = (ag * (n - 1) + max(x, 0)) / n, (al * (n - 1) + max(-x, 0)) / n
            exp[i] = 100 - 100 / (1 + ag / al)
        got = B.rsi_series(c, n)
        for i, v in exp.items():
            self.assertAlmostEqual(got[i], v, places=9)

    def test_macd_is_ema_difference_and_signal_ema(self):
        c = [b[4] for b in BARS]
        line, sig = B.macd_series(c, 12, 26, 9)
        e12, e26 = T.ema_series(c, 12), T.ema_series(c, 26)
        self.assertIsNone(line[24])
        self.assertAlmostEqual(line[300], e12[300] - e26[300], places=10)
        first = 25
        self.assertAlmostEqual(sig[first + 8], sum(line[first:first + 9]) / 9, places=10)
        self.assertIsNone(sig[first + 7])

    def test_supertrend_turns_on_a_v_shape(self):
        bars, p = [], 100.0
        for i in range(120):
            p += -1.0 if i < 60 else 1.0
            bars.append((i, p, p + 0.3, p - 0.3, p))
        d = B.supertrend_series(bars, 10, 3.0)
        self.assertEqual(d[55], -1)
        self.assertEqual(d[119], 1)
        flips = [i for i in range(1, len(d)) if d[i] == 1 and d[i - 1] == -1]
        self.assertEqual(len(flips), 1)
        self.assertGreater(flips[0], 60)


class TestLogic(unittest.TestCase):
    def test_and_or(self):
        a, b = [True, True, False, False], [True, False, True, False]
        self.assertEqual(B.combine("and", [a, b]), [True, False, False, False])
        self.assertEqual(B.combine("or", [a, b]), [True, True, True, False])

    def test_nested_groups(self):
        vals = dict(breakout=[1, 1, 1, 0, 1], rsi_side=[1, 0, 0, 1, 0], macd_side=[0, 0, 1, 1, 0])
        spec = B.clean_spec(dict(join="and", items=[dict(id="breakout"),
                                                    dict(join="or", items=[dict(id="rsi_side"), dict(id="macd_side")])]))
        with mock.patch.object(B, "evaluate", lambda c, *a, **k: [bool(x) for x in vals[c["id"]]]):
            self.assertEqual(B.truth(spec, [None] * 5, None, 1, H1), [True, False, True, False, False])
            spec_or = dict(spec, join="or")
            self.assertEqual(B.truth(spec_or, [None] * 5, None, 1, H1), [True, True, True, True, True])

    def test_signal_on_the_candle_rules_turn_true_only(self):
        spec = B.clean_spec(dict(items=[dict(id="rsi_side")]))
        pattern = [False, True, True, True, False, True]
        bars = [(i * H1, 100, 101, 99, 100) for i in range(6)]
        with mock.patch.object(B, "truth", lambda *a, **k: pattern):
            sig = B.signals(bars, [1.0] * 6, spec, 1, H1)
        self.assertEqual([s[0] for s in sig], [1, 5])
        self.assertEqual(sig[0][1], "market")
        self.assertAlmostEqual(sig[0][3], 100 - 1.5)  # default stop: 1.5 x ATR below the close

    def test_event_window(self):
        self.assertEqual(B._spread({2}, 6, 3), [False, False, True, True, True, False])

    def test_validation(self):
        with self.assertRaisesRegex(ValueError, "VWAP is not available"):
            B.clean_condition(dict(id="vwap"))
        with self.assertRaisesRegex(ValueError, "unknown condition"):
            B.clean_condition(dict(id="magic"))
        with self.assertRaisesRegex(ValueError, "fast EMA must be shorter"):
            B.clean_condition(dict(id="ema_cross", params=dict(fast=50, slow=20)))
        with self.assertRaisesRegex(ValueError, "at most 6"):
            B.clean_spec(dict(items=[dict(id="breakout")] * 7))
        with self.assertRaisesRegex(ValueError, "nested"):
            B.clean_spec(dict(items=[dict(join="or", items=[dict(join="and", items=[dict(id="breakout")])])]))
        with self.assertRaisesRegex(ValueError, "between"):
            B.clean_condition(dict(id="rsi_cross", params=dict(level=99)))
        self.assertEqual(B.clean_spec(dict(items=[dict(id="breakout")]))["stop"], dict(type="atr", mult=1.5))

    def test_plain_words_and_settings_id(self):
        spec = B.clean_spec(dict(join="and", items=[dict(id="liquidity_sweep"),
                                                    dict(join="or", items=[dict(id="rsi_cross"), dict(id="macd_cross")])]))
        lines = B.describe(spec, "short", "1h", 2.0)
        txt = "\n".join(lines)
        self.assertIn("Go SHORT when ALL", txt)
        self.assertIn("ANY of", txt)
        self.assertIn("crosses down through 70", txt)
        self.assertIn("One take-profit at 2R", txt)
        self.assertIn("No partial exits", txt)
        c = dict(side="short", tf="1h", rr=2.0, max_hold="7d", slippage=1.0, slippage_unit="bps")
        _, a = SL.locked_settings(c, spec)
        _, b = SL.locked_settings(dict(c, rr=2.5), spec)
        self.assertNotEqual(a, b)
        self.assertEqual(a, SL.locked_settings(dict(c), json.loads(json.dumps(spec)))[1])


class TestEngine(unittest.TestCase):
    def test_builder_through_the_engine(self):
        spec = B.clean_spec(dict(items=[dict(id="supertrend_flip")], stop=dict(type="atr", mult=1.5)))
        g = dict(sgn=1, rr=2.0)
        trades, found, _ = R.replay_rule(BASE, R.BUILDER, spec, g, tf="1h", fee_pct=0.05, slip_bps=1.0)
        self.assertGreater(found, 5)
        self.assertTrue(trades)
        for t in trades:
            risk = t["entry"] - t["sl"]
            self.assertGreater(risk, 0)
            self.assertAlmostEqual(t["tp"], t["entry"] + 2.0 * risk, places=6)  # one take-profit at 2R
        filled = [t for t in trades if t.get("filled")]
        for a, b in zip(filled, filled[1:]):  # one trade at a time
            self.assertGreaterEqual(b["placed"], a["exit"])

    def test_later_period_does_not_leak(self):
        spec = B.clean_spec(dict(items=[dict(id="rsi_cross", params=dict(level=40))]))
        g = dict(sgn=1, rr=1.5)
        full, _, _ = R.replay_rule(BASE, R.BUILDER, spec, g, tf="1h")
        frm, to = BASE[0][0], BASE[-1][0] + M15
        cut = SL.split_time(frm, to)
        lp = SL.later_period(full, frm, to)
        self.assertEqual(lp["split_ms"], cut)
        early = [t for t in full if T and t["status"] in ("tp", "sl", "time") and t["signal" if "signal" in t else "placed"] < cut]
        self.assertEqual(lp["earlier"]["trades"], len(early))
        # the earlier part's signals are the same when the later candles do not exist
        trunc, _, _ = R.replay_rule([b for b in BASE if b[0] < cut], R.BUILDER, spec, g, tf="1h")
        self.assertEqual([t["placed"] for t in trunc if t["placed"] < cut and t["status"] in ("tp", "sl", "time")
                          and t["exit"] < cut],
                         [t["placed"] for t in full if t["placed"] < cut and t["status"] in ("tp", "sl", "time")
                          and t["exit"] < cut])

    def test_later_period_assigns_by_signal_time(self):
        tr = [dict(status="tp", placed=10, signal=10, exit=95, r_net=1.0, filled=11),
              dict(status="sl", placed=70, signal=70, exit=80, r_net=-1.0, filled=71)]
        lp = SL.later_period(tr, 0, 100)
        self.assertEqual((lp["earlier"]["trades"], lp["later"]["trades"]), (1, 1))  # exit after the cut stays earlier
        self.assertEqual(lp["status"], "too_few")

    def test_disagreement_is_said_plainly(self):
        tr = [dict(status="tp", signal=i, placed=i, exit=i + 1, r_net=1.0) for i in range(0, 60, 6)] + \
             [dict(status="sl", signal=i, placed=i, exit=i + 1, r_net=-1.0) for i in range(70, 100, 3)]
        lp = SL.later_period(tr, 0, 100)
        self.assertEqual(lp["status"], "disagrees")
        self.assertIn("DISAGREES", lp["text"])


class TestDiscovery(unittest.TestCase):
    def test_combination_cap(self):
        c = [cond("breakout"), cond("rsi_side"), cond("macd_side"), cond("htf_trend")]
        self.assertEqual(len(SL.combinations(c[:2])), 3)
        self.assertEqual(len(SL.combinations(c[:3])), 7)
        self.assertEqual(len(SL.combinations(c)), 11)
        self.assertEqual(SL.MAX_COMBINATIONS, 11)
        self.assertEqual(SL.combinations(c)[-1], (0, 1, 2, 3))
        with self.assertRaisesRegex(ValueError, "2 to 4"):
            SL.combinations(c + [cond("ema_cross")])
        with self.assertRaisesRegex(ValueError, "2 to 4"):
            SL.combinations(c[:1])

    def test_multiple_testing_bar_rises_with_tries(self):
        self.assertAlmostEqual(SL.t_needed(1), 1.64, places=2)
        self.assertGreater(SL.t_needed(11), SL.t_needed(3))
        self.assertAlmostEqual(SL.t_needed(11), 2.61, places=2)

    def row(self, name, combo, closed, exp, t, later="agrees", clears=True):
        return dict(name=name, combo=combo, size=len(combo), closed=closed, expectancy_r=exp, t_stat=t,
                    sample="too_few" if closed < 15 else "small" if closed < 30 else "ok", later_status=later,
                    later_expectancy_r=0.1, later_trades=10, clears_bar=clears)

    def test_no_winner_from_a_tiny_sample(self):
        rows = [self.row("A", [0], 80, -0.1, -0.5, clears=False), self.row("B", [1], 60, 0.02, 0.2, clears=False),
                self.row("A + B", [0, 1], 12, 0.9, 3.5)]
        lines, lead = SL.discovery_summary(rows, 3, SL.t_needed(3))
        self.assertTrue(lead.startswith("No combination stands out once 3 tries"))
        self.assertTrue(any("too few to judge" in x for x in lines))
        rows2 = rows[:2] + [self.row("A + B", [0, 1], 22, 0.9, 1.5, clears=False)]
        self.assertTrue(any("not as proof" in x for x in SL.discovery_summary(rows2, 3, SL.t_needed(3))[0]))

    def test_lead_needs_bar_sample_and_later_period(self):
        rows = [self.row("A", [0], 120, 0.3, 3.2), self.row("B", [1], 90, 0.4, 3.0, later="disagrees")]
        _, lead = SL.discovery_summary(rows, 3, SL.t_needed(3))
        self.assertTrue(lead.startswith("A clears the bar for 3 tries"))
        self.assertIn("Past results only", lead)


TMP = tempfile.mkdtemp(prefix="chronos-lab-")
os.environ.pop("DATABASE_URL", None)
os.environ["SQLITE_PATH"] = os.path.join(TMP, "lab.db")
os.environ["SECRET_KEY"] = "test-secret-key-not-used-in-production"
os.environ["COOKIE_INSECURE"] = "1"
os.environ.pop("REQUIRE_LOGIN", None)
_spec = importlib.util.spec_from_file_location("chronos_web_lab", os.path.join(ROOT, "web", "app.py"))
web = importlib.util.module_from_spec(_spec)
sys.modules["chronos_web_lab"] = web
_spec.loader.exec_module(web)

BODY = dict(market="BTC", side="long", tf="1h", days=180, rr=2, max_hold="7d", slippage=1,
            rules=dict(join="and", items=[dict(id="liquidity_sweep"), dict(id="htf_trend")],
                       stop=dict(type="candle", mult=0.25)))


class TestWeb(unittest.TestCase):
    def setUp(self):
        web.auth.reset_engine()
        if os.path.exists(os.environ["SQLITE_PATH"]):
            os.remove(os.environ["SQLITE_PATH"])
        web.auth.reset_auth_limits()
        web.reset_rate_limits()
        web.app.config["TESTING"] = True
        self.c = web.app.test_client()

    def csrf(self):
        return {"X-CSRF-Token": self.c.get("/api/auth/me").get_json()["csrf"]}

    def test_page_and_catalogue(self):
        self.assertEqual(self.c.get("/lab").status_code, 200)
        j = self.c.get("/api/lab/catalogue").get_json()
        ids = [i["id"] for g in j["groups"] for i in g["items"]]
        for need in ("liquidity_sweep", "fvg_retest", "breakout", "zone_retest", "ema_cross", "htf_trend",
                     "rsi_cross", "macd_cross", "supertrend_dir"):
            self.assertIn(need, ids)
        self.assertEqual(j["unavailable"][0]["id"], "vwap")
        self.assertEqual(j["discovery"]["max_combinations"], 11)
        html = self.c.get("/lab").get_data(as_text=True)
        self.assertIn('href="/copy-trading"', html)  # copy trading stays in the navigation
        self.assertIn('data-nav="lab"', html)

    def test_confirm_required(self):
        j = self.c.post("/api/lab/describe", json=BODY).get_json()
        self.assertTrue(j["settings_id"])
        self.assertTrue(any("Go LONG" in x for x in j["rules_text"]))
        r = self.c.post("/api/lab/build", json=BODY)
        self.assertEqual(r.status_code, 400)
        self.assertIn("confirm", r.get_json()["error"])
        web.reset_rate_limits()
        r = self.c.post("/api/lab/build", json=dict(BODY, confirmed=True, settings_id="000000000000"))
        self.assertEqual(r.status_code, 400)
        web.reset_rate_limits()
        with mock.patch.object(web, "run_engine", return_value=web.app.response_class("{}", mimetype="application/json")) as re_:
            r = self.c.post("/api/lab/build", json=dict(BODY, confirmed=True, settings_id=j["settings_id"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(re_.call_count, 1)

    def test_discover_cap_enforced(self):
        r = self.c.post("/api/lab/discover", json=dict(BODY, conditions=[dict(id=x) for x in
                                                                         ("breakout", "ema_cross", "rsi_side", "macd_side", "htf_trend")]))
        self.assertEqual(r.status_code, 400)

    def test_save_builder_strategy_and_snapshot(self):
        r = self.c.post("/api/auth/signup", json={"email": "lab@example.com", "password": "correct horse battery"}, headers=self.csrf())
        self.assertIn(r.status_code, (200, 201))
        body = dict(name="Sweep in an uptrend", setup_type="builder", rules=BODY["rules"], side="long",
                    markets=["BTC"], tf="1h", days=180, rr=2, max_hold="7d", slippage=1)
        r = self.c.post("/api/library/strategies", json=body, headers=self.csrf())
        self.assertEqual(r.status_code, 201, r.get_json())
        sp = r.get_json()["strategy"]["spec"]
        self.assertEqual(sp["setup_type"], "builder")
        self.assertEqual(sp["rules"]["items"][0]["params"]["lookback"], 20)
        bad = dict(body, rules=dict(items=[dict(id="vwap")]))
        self.assertEqual(self.c.post("/api/library/strategies", json=bad, headers=self.csrf()).status_code, 400)
        out = dict(generated="2026-12-03T08:00:00Z", settings_id=sp["settings_id"], settings=dict(side="long", tf="1h", rr=2.0),
                   market=dict(market_id="binance|BTCUSDT"), result=dict(closed=39, expectancy_r=-0.47),
                   edge=dict(score=0, band="none", label="No evidence"), provenance=dict(days=180, fingerprint="abc"),
                   later_period=dict(status="too_few", later=dict(trades=2, expectancy_r=0.1)),
                   trades=[dict(placed=1)], candles=[[1, 2, 3, 4, 5]])
        snap = web.library.snapshot_from_lab(out)
        self.assertNotIn("trades", snap)
        self.assertNotIn("placed", json.dumps(snap))
        self.assertNotIn("candles", snap)
        self.assertEqual(snap["params"]["settings_id"], sp["settings_id"])


if __name__ == "__main__":
    unittest.main()
