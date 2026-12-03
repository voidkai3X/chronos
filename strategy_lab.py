#!/usr/bin/env python3
"""CHRONOS Strategy Lab (Phase 3): Strategy Builder tests and the Edge Discovery Engine.

  python3 strategy_lab.py build spec.json [out.json]
  python3 strategy_lab.py discover spec.json [out.json]

spec = {market, side, tf, days, rr, max_hold, slippage, slippage_unit, end_ms,
        build:    rules (see builder.py), check_market (optional second market, same locked settings)
        discover: conditions [2..4 builder conditions], stop}

Every run goes through tester.run_cli in rule mode with the builder rule set, so fees, slippage, the conservative
same-candle rule, no look-ahead and data provenance are the engine's own. In one call every run reuses the same
loaded candles (one fixed end time; the candle loader is memoised in this process) and the data fingerprint of
every row is checked. Read-only; never places orders.

Curve-fit guard: the settings are locked (shown with a settings id) and the test window is split by TIME into an
earlier part (the first 2/3) and a later part (the last 1/3). Trades are assigned by the time their signal candle
closed. Signals are causal, so a signal in the earlier part is the same whether or not the later candles exist.
"""
import itertools, json, math, statistics, sys, time

import builder as B
import edge_score as ES
import tester as T

SPLIT = 2 / 3
MAX_DISCOVERY_CONDITIONS = 4
MIN_DISCOVERY_CONDITIONS = 2
MAX_COMBINATIONS = 11   # 4 singles + 6 pairs + 1 full set
SMALL_SAMPLE = 30       # Edge Score's "small sample" line
ALPHA = 0.05


# ---------------------------------------------------------------- shared
def _memo_candles():
    """Same candles for every run in this process (one fixed window)."""
    if getattr(T.fetch_candles, "_lab_memo", False):
        return
    orig, memo = T.fetch_candles, {}

    def cached(m, interval, start_ms, end_ms, refresh=False):
        key = (m["market_id"], interval, start_ms, end_ms)
        if key not in memo:
            memo[key] = (orig(m, interval, start_ms, end_ms, refresh=refresh),
                         T.LAST_PROVENANCE.get((m["market_id"], interval)))
        bars, prov = memo[key]
        T.LAST_PROVENANCE[(m["market_id"], interval)] = prov
        return bars
    cached._lab_memo = True
    T.fetch_candles = cached


def clean_common(spec):
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    side = str(spec.get("side") or "").lower()
    if side not in ("long", "short"):
        raise ValueError("side must be long or short")
    tf = str(spec.get("tf") or "1h").lower()
    if tf not in T.SETUP_TFS:
        raise ValueError("tf must be 5m, 15m, 30m, 1h, 4h or 1d")
    try:
        days = int(spec.get("days") or T.DEFAULT_DAYS)
        rr = float(spec.get("rr") or 2)
    except (TypeError, ValueError):
        raise ValueError("days and rr must be numbers") from None
    if not 30 <= days <= 180:
        raise ValueError("days must be between 30 and 180")
    if not (0.2 <= rr <= 20) or rr != rr:
        raise ValueError("the take-profit R multiple must be between 0.2 and 20")
    mh = str(spec.get("max_hold") or "7d").strip().lower()
    if mh != "none":
        try:
            ms = T.parse_dur(mh)
        except Exception:
            raise ValueError("time stop must look like 24h, 3d or none") from None
        if not 3600_000 <= ms <= 30 * 86400_000:
            raise ValueError("time stop must be between 1h and 30d, or none")
    unit = str(spec.get("slippage_unit") or "bps").lower()
    if unit not in ("bps", "ticks"):
        raise ValueError("slippage_unit must be bps or ticks")
    sl = spec.get("slippage")
    sl = (T.DEFAULT_SLIPPAGE_BPS if unit == "bps" else 0.0) if sl in (None, "") else float(sl)
    if sl != sl or sl < 0 or sl > (100 if unit == "bps" else 1000):
        raise ValueError("slippage must be 0 to 100 bps, or 0 to 1000 ticks")
    market = str(spec.get("market") or "").strip()
    if not market:
        raise ValueError("market is required")
    return dict(market=market, side=side, tf=tf, days=days, rr=round(rr, 4), max_hold=mh, slippage=sl,
                slippage_unit=unit, end_ms=spec.get("end_ms"))


def locked_settings(c, rules):
    """Everything that decides the trades except the market and window. Its id changes if any setting changes."""
    s = dict(side=c["side"], tf=c["tf"], rr=c["rr"], max_hold=c["max_hold"], slippage=c["slippage"],
             slippage_unit=c["slippage_unit"], rules=rules)
    return s, B.fingerprint(s)


def argv_for(c, rules, end_ms, market=None):
    iv = T.exec_interval_for(c["tf"])
    long_ = c["side"] == "long"
    av = [market or c["market"], c["side"], "--entry=+0%", f"--sl={'-1%' if long_ else '+1%'}", f"--tp={c['rr']!r}R",
          "--days", str(c["days"]), "--interval", iv, "--end-ms", str(end_ms), "--mode", "rule",
          "--rule", "builder", "--rule-params", json.dumps(rules), "--setup-tf", c["tf"],
          "--max-hold", c["max_hold"], "--expiry", "72h"]
    if c["slippage_unit"] == "ticks" and c["slippage"]:
        av.append(f"--slippage-ticks={float(c['slippage'])!r}")
    else:
        av.append(f"--slippage-bps={float(c['slippage'])!r}")
    return av


def end_time(c):
    now = int(time.time() * 1000)
    step = T.STEP[T.exec_interval_for(c["tf"])]
    end_ms = now - now % step
    if c.get("end_ms"):
        end_ms = min(int(c["end_ms"]), end_ms)
    return end_ms - end_ms % step


def run_once(c, rules, end_ms, market=None):
    a = T.build_parser().parse_args(argv_for(c, rules, end_ms, market))
    out, trades, _txt = T.run_cli(a)
    return out, trades


def signal_time(t):
    return t.get("signal") or t.get("placed")


def split_time(from_ms, to_ms, split=SPLIT):
    return int(from_ms + (to_ms - from_ms) * split)


def later_period(trades, from_ms, to_ms, split=SPLIT):
    """Earlier vs later part of the window, by signal time. Settings are not refitted on either part."""
    cut = split_time(from_ms, to_ms, split)
    closed = sorted(ES.MX.closed_trades(trades), key=signal_time)
    ins = [t for t in closed if signal_time(t) < cut]
    oos = [t for t in closed if signal_time(t) >= cut]
    e, l = ES.block(ins), ES.block(oos)
    ee, le = e["expectancy_r"] or 0, l["expectancy_r"] or 0
    if l["trades"] < 5 or e["trades"] < 5:
        status, text = "too_few", (f"Too few trades to compare the parts ({e['trades']} earlier, {l['trades']} later). "
                                   "This is not evidence either way.")
    elif ee > 0 and le > 0:
        status, text = "agrees", (f"The later period agrees: positive in both parts ({ee:+.2f}R earlier, {le:+.2f}R "
                                  "later per trade).")
    elif ee > 0 >= le:
        status, text = "disagrees", (f"The later period DISAGREES: {ee:+.2f}R per trade earlier but {le:+.2f}R later. "
                                     "What worked in the earlier part did not carry on. Treat the earlier result as "
                                     "likely luck or curve-fitting.")
    elif ee <= 0 < le:
        status, text = "disagrees", (f"The parts disagree: {ee:+.2f}R per trade earlier, {le:+.2f}R later. One good "
                                     "stretch is not an edge.")
    else:
        status, text = "both_negative", f"Lost money in both parts ({ee:+.2f}R earlier, {le:+.2f}R later per trade)."
    if status in ("agrees", "disagrees") and l["trades"] < 15:
        text += f" The later part has only {l['trades']} trades, so this is a rough check."
    return dict(split=round(split, 3), split_ms=cut, from_ms=from_ms, to_ms=to_ms, earlier=e, later=l,
                status=status, text=text,
                rule=(f"Window split by time: earlier = first {round(split * 100)}% of the test window, later = the "
                      "rest. Each trade belongs to the part where its signal candle closed. The settings were fixed "
                      "before the test and are the same in both parts."))


def provenance(out):
    d = out["data"]
    prov = d.get("provenance") or {}
    return dict(market=out["market"]["market_id"], from_ms=d["from_ms"], to_ms=d["to_ms"], days=d["days"],
                bars=d["bars"], interval=d["interval"], fingerprint=d.get("fingerprint"),
                text=d.get("provenance_text"),
                sources=sorted({sg.get("source") for sg in prov.get("segments") or [] if sg.get("source")}))


def metrics_row(out, trades):
    s, nt = out["stats"], out["stats"]["net"]
    edge = out.get("edge") or {}
    closed = sorted(ES.MX.closed_trades(trades), key=lambda x: x["exit"])
    eq, run = [], 0.0
    for x in closed:
        run += x["r_net"]
        eq.append([x["exit"], round(run, 3)])
    return dict(setups=s["setups_identified"], closed=s["closed"], unfilled=s["unfilled"], wins=nt["wins"],
                losses=nt["losses"], win_rate=nt["win_rate"], expectancy_r=nt["expectancy_r"],
                profit_factor=nt["profit_factor"], profit_factor_infinite=nt["profit_factor_infinite"],
                total_r=nt["total_r"], max_drawdown_r=nt["max_drawdown_r"], t_stat=nt["t_stat"],
                costs_r=s["costs"]["total_r"], avg_hours=s["duration_h"]["avg"],
                edge_score=edge.get("score"), edge_label=edge.get("label"), edge_band=edge.get("band"),
                verdict=out["result"]["verdict"], equity=eq,
                sample=("too_few" if s["closed"] < T.MIN_SAMPLES else "small" if s["closed"] < SMALL_SAMPLE else "ok"))


def costs_block(out):
    return dict(fees=out["fees"], slippage=out["costs"]["slippage"]["text"],
                tie_rule=out["params"].get("tie_rule"), lookahead_rule=out["params"].get("lookahead_rule"))


# ---------------------------------------------------------------- Strategy Builder
def build(spec):
    c = clean_common(spec)
    rules = B.clean_spec(spec.get("rules"))
    settings, sid = locked_settings(c, rules)
    if spec.get("settings_id") and spec["settings_id"] != sid:
        raise ValueError("these rules are not the ones you confirmed; check the rules again before testing")
    check = str(spec.get("check_market") or "").strip() or None
    _memo_candles()
    end_ms = end_time(c)
    out, trades = run_once(c, rules, end_ms)
    prov = provenance(out)
    row = metrics_row(out, trades)
    lp = later_period(trades, prov["from_ms"], prov["to_ms"])
    other = None
    if check:
        try:
            m2 = T.resolve_market(check, T.load_markets())
            if m2["market_id"] == out["market"]["market_id"]:
                raise SystemExit("the second market is the same as the first")
            o2, tr2 = run_once(c, rules, end_ms, market=m2["market_id"])
            p2 = provenance(o2)
            other = dict(market=m2["market_id"], **metrics_row(o2, tr2), provenance=p2,
                         later_period=later_period(tr2, p2["from_ms"], p2["to_ms"]))
            other.pop("equity", None)
        except SystemExit as ex:
            other = dict(market=check, error=str(ex))
    notes = guard_notes(row, lp, other)
    return dict(tool="chronos-strategy-builder", generated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                engine_version=out.get("engine_version"), settings=settings, settings_id=sid,
                rules_text=B.describe(rules, c["side"], c["tf"], c["rr"], c["max_hold"]),
                market=out["market"], provenance=prov, costs=costs_block(out), result=row,
                edge=out.get("edge"), analytics=out.get("analytics"), later_period=lp, other_market=other,
                data_quality=out.get("data_quality"), conditions=(out.get("conditions") or {}).get("summary"),
                notes=notes, trades=[_trade_public(t) for t in trades][:2000])


def _trade_public(t):
    keep = ("market", "placed", "filled", "exit", "status", "entry", "sl", "tp", "fill_px", "exit_px", "r_net",
            "r_gross", "signal")
    return {k: t.get(k) for k in keep if k in t}


def guard_notes(row, lp, other):
    n = ["Settings are locked for this test and shown with their settings id. Changing any setting gives a new id "
         "and a new test.",
         "If you change settings after looking at the later period, that period is no longer unseen. Judge a "
         "changed rule set on a new window or another market."]
    if row["sample"] == "too_few":
        n.append(f"Only {row['closed']} closed trades: too few to judge. This is not an edge.")
    elif row["sample"] == "small":
        n.append(f"{row['closed']} closed trades is a small sample; the Edge Score is capped for it.")
    if lp["status"] == "disagrees":
        n.append("The later period disagrees with the earlier one, so this result should not be treated as an edge.")
    if other and not other.get("error"):
        if (row["expectancy_r"] or 0) > 0 and (other["expectancy_r"] or 0) <= 0:
            n.append(f"On {other['market']} the same locked settings did not make money ({other['expectancy_r']:+.3f}R "
                     "per trade). The idea may be specific to one market or to chance.")
    return n


# ---------------------------------------------------------------- Edge Discovery
def combinations(conds):
    """Each condition alone, every pair, and the full set (if 3+). Capped at MAX_COMBINATIONS."""
    k = len(conds)
    if not MIN_DISCOVERY_CONDITIONS <= k <= MAX_DISCOVERY_CONDITIONS:
        raise ValueError(f"pick {MIN_DISCOVERY_CONDITIONS} to {MAX_DISCOVERY_CONDITIONS} conditions")
    idx = [(i,) for i in range(k)] + list(itertools.combinations(range(k), 2))
    if k >= 3:
        idx.append(tuple(range(k)))
    if len(idx) > MAX_COMBINATIONS:
        raise ValueError(f"at most {MAX_COMBINATIONS} combinations")
    return idx


def t_needed(k_tests, alpha=ALPHA):
    """One-sided t (normal approx.) a result needs when k_tests were tried (Bonferroni: alpha / k)."""
    return round(statistics.NormalDist().inv_cdf(1 - alpha / max(1, k_tests)), 2)


def discover(spec):
    c = clean_common(spec)
    raw = spec.get("conditions")
    if not isinstance(raw, list):
        raise ValueError("conditions must be a list")
    conds = [B.clean_condition(x) for x in raw]
    ids = [x["id"] for x in conds]
    if len(set(json.dumps(x, sort_keys=True) for x in conds)) != len(conds):
        raise ValueError("each condition can be picked once")
    stop = B.clean_stop(spec.get("stop"))
    combos = combinations(conds)
    _memo_candles()
    end_ms = end_time(c)
    bar = t_needed(len(combos))
    rows, first, fps = [], None, set()
    for combo in combos:
        rules = B.clean_spec(dict(join="and", items=[conds[i] for i in combo], stop=stop))
        name = " + ".join(B.CATALOGUE[ids[i]]["label"] for i in combo)
        try:
            out, trades = run_once(c, rules, end_ms)
        except SystemExit as ex:
            if first is None:
                raise
            rows.append(dict(name=name, combo=list(combo), size=len(combo), error=str(ex)))
            continue
        prov = provenance(out)
        first = first or (out, prov)
        fps.add(prov["fingerprint"])
        r = metrics_row(out, trades)
        r.pop("equity", None)
        lp = later_period(trades, prov["from_ms"], prov["to_ms"])
        clears = r["sample"] != "too_few" and (r["expectancy_r"] or 0) > 0 and (r["t_stat"] or 0) >= bar
        rows.append(dict(name=name, combo=list(combo), size=len(combo), settings_id=B.fingerprint(rules), **r,
                         later_trades=lp["later"]["trades"], later_expectancy_r=lp["later"]["expectancy_r"],
                         earlier_expectancy_r=lp["earlier"]["expectancy_r"], later_status=lp["status"],
                         clears_bar=bool(clears)))
    out0, prov0 = first
    ok = [r for r in rows if not r.get("error")]
    summary, lead = discovery_summary(ok, len(combos), bar)
    return dict(tool="chronos-edge-discovery", generated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                engine_version=out0.get("engine_version"), market=out0["market"], provenance=prov0,
                same_candles=len(fps) == 1, costs=costs_block(out0),
                settings=dict(side=c["side"], tf=c["tf"], rr=c["rr"], max_hold=c["max_hold"], stop=stop,
                              slippage=c["slippage"], slippage_unit=c["slippage_unit"], conditions=conds),
                conditions_text=[B.condition_text(x, c["side"]) for x in conds],
                stop_text=B.stop_text(stop, c["side"]),
                combinations_tried=len(combos), cap=dict(max_conditions=MAX_DISCOVERY_CONDITIONS,
                                                         max_combinations=MAX_COMBINATIONS),
                t_needed=bar, rows=rows, summary=summary, lead=lead,
                method=[f"{len(combos)} combinations were tested on the same candles and the same window "
                        f"({prov0['fingerprint']}). Each combination joins its conditions with AND.",
                        f"Multiple-testing control: with {len(combos)} tries, a combination needs a t-statistic of "
                        f"{bar:g} or more (5% one-sided, Bonferroni-adjusted for {len(combos)} tests) before it is "
                        f"called anything but noise, and at least {SMALL_SAMPLE} closed trades and a positive later "
                        "period before it is named as the lead.",
                        f"Cap: at most {MAX_DISCOVERY_CONDITIONS} conditions, so at most {MAX_COMBINATIONS} "
                        "combinations (each alone, every pair, and the full set), to keep a run usable on the free "
                        "server.",
                        "More conditions usually means fewer trades. Fewer trades makes a result noisier, not "
                        "better: an extra filter is only useful if it holds up in the later period too."])


def discovery_summary(rows, k, bar):
    lines = []
    few = [r for r in rows if r["sample"] == "too_few"]
    if few:
        lines.append(f"{len(few)} of {len(rows)} combinations had fewer than {T.MIN_SAMPLES} closed trades: too few to "
                     "judge (" + "; ".join(f"{r['name']} {r['closed']}" for r in few) + ").")
    for r in rows:
        if r["size"] < 2:
            continue
        parts = [x for x in rows if x["size"] == 1 and x["combo"][0] in r["combo"]]
        if parts and r["closed"] < min(p["closed"] for p in parts) and (r["expectancy_r"] or 0) > max(
                (p["expectancy_r"] or 0) for p in parts) and r["sample"] == "small":
            lines.append(f"{r['name']} looks better per trade than its parts but on only {r['closed']} trades. "
                         "Treat that as a filter that shrank the sample, not as proof.")
    cands = [r for r in rows if r["clears_bar"] and r["closed"] >= SMALL_SAMPLE and r["later_status"] == "agrees"]
    if cands:
        best = max(cands, key=lambda r: r["t_stat"])
        lead = (f"{best['name']} clears the bar for {k} tries: {best['expectancy_r']:+.3f}R per trade over "
                f"{best['closed']} trades, t = {best['t_stat']:.2f} (needed {bar:g}), positive in the later period "
                f"({best['later_expectancy_r']:+.3f}R over {best['later_trades']}). Past results only: test it again "
                "on a new window before trusting it.")
    else:
        pos = [r for r in rows if (r["expectancy_r"] or 0) > 0 and r["sample"] != "too_few"]
        lead = (f"No combination stands out once {k} tries are accounted for. "
                + (f"{len(pos)} were positive after costs, but none had t >= {bar:g} with {SMALL_SAMPLE}+ trades and "
                   "a positive later period." if pos else "None made money after costs with enough trades."))
    return lines, lead


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) < 2 or argv[0] not in ("build", "discover"):
        raise SystemExit(__doc__)
    spec = json.load(open(argv[1]))
    try:
        out = build(spec) if argv[0] == "build" else discover(spec)
    except ValueError as ex:
        raise SystemExit(str(ex)) from None
    txt = json.dumps(out, indent=1)
    if len(argv) > 2:
        open(argv[2], "w").write(txt)
    else:
        print(txt)


if __name__ == "__main__":
    main()
