#!/usr/bin/env python3
"""CHRONOS Strategy Builder (Phase 3): IF/THEN rules a trader assembles from a fixed condition catalogue.

No code and no free text: a rule set is a small JSON object of catalogue ids, numeric settings and AND/OR joins.
Nothing is parsed from natural language.

  {"join": "and", "items": [{"id": "liquidity_sweep", "params": {"lookback": 20}},
                            {"join": "or", "items": [{"id": "rsi_cross"}, {"id": "macd_cross"}]}],
   "stop": {"type": "atr", "mult": 1.5}}

How a rule set becomes trades (strategies.replay_rule runs it, so fees, slippage, the same-candle rule and the
one-trade-at-a-time rule are the engine's own):
  - Every condition is evaluated on CLOSED candles of the setup timeframe. The value at candle i reads only
    candles 0..i. The higher-timeframe trend condition reads only 4h candles closed at candle i's close.
  - Event conditions (a crossover, a sweep, ...) count as true on the candle they happen and for the next
    `within - 1` candles, so two events a candle or two apart can be combined with AND.
  - State conditions (RSI above 50, Supertrend up, ...) are true while the state holds.
  - A trade is signalled on the candle where the whole rule set turns true (it was false on the candle before).
  - Entry at market when that candle closes (filled at the next candle's open, plus slippage).
  - Stop: `atr` = mult x ATR(14) from the signal close; `candle` = beyond the signal candle's low (long) or high
    (short) by mult x ATR(14).
  - Target: ONE take-profit at the trader's R multiple (the --tp NR the engine already supports). No partials.
Short rules are the mirror image of long rules.

VWAP is not in the catalogue: the candles Chronos Edge loads carry no volume, and VWAP without volume would not
be VWAP. It is listed in UNAVAILABLE with that reason.
"""
import bisect, hashlib, json

import tester as T

MAX_CONDITIONS = 6
MAX_GROUPS = 3
JOINS = ("and", "or")


def P(default, lo, hi, label, integer=False):
    return dict(default=default, lo=lo, hi=hi, label=label, integer=integer)


WITHIN = P(3, 1, 20, "counts for this many candles", integer=True)

# group: shown as a heading in the builder. kind: event | state.
# rule / rule_short: the written detection rule, with {param} placeholders filled from the settings.
CATALOGUE = {
    "liquidity_sweep": dict(
        label="Liquidity sweep", group="Price action", kind="event",
        params=dict(lookback=P(20, 5, 200, "look-back candles", True), within=WITHIN),
        rule="A candle trades below the lowest low of the previous {lookback} candles (where sell stops sit) and "
             "closes back above that low.",
        rule_short="A candle trades above the highest high of the previous {lookback} candles and closes back "
                   "below that high.",
        reuses="strategies.py liquidity_sweep detector"),
    "fvg_retest": dict(
        label="Fair value gap retest", group="Price action", kind="event",
        params=dict(min_gap_atr=P(0.2, 0.0, 5.0, "minimum gap (x ATR)"),
                    valid_bars=P(12, 1, 200, "gap stays open for (candles)", True), within=WITHIN),
        rule="A bullish gap forms when candle 3's low is above candle 1's high by at least {min_gap_atr} x ATR(14). "
             "Within the next {valid_bars} candles, a candle dips into the gap (its low reaches candle 3's low) and "
             "closes above the bottom of the gap. Each gap is used once; a close below the gap cancels it.",
        rule_short="A bearish gap forms when candle 3's high is below candle 1's low by at least {min_gap_atr} x "
                   "ATR(14). Within the next {valid_bars} candles, a candle rallies into the gap (its high reaches "
                   "candle 3's high) and closes below the top of the gap. Each gap is used once.",
        reuses="strategies.py fair value gap detector (gap formation)"),
    "breakout": dict(
        label="Breakout", group="Price action", kind="event",
        params=dict(lookback=P(20, 5, 200, "look-back candles", True), within=WITHIN),
        rule="A candle closes above the highest high of the previous {lookback} candles, and the candle before had "
             "not.",
        rule_short="A candle closes below the lowest low of the previous {lookback} candles, and the candle before "
                   "had not.",
        reuses="strategies.py breakout detector"),
    "zone_retest": dict(
        label="Demand / supply zone retest", group="Price action", kind="event",
        params=dict(max_age=P(120, 5, 500, "zone stays fresh for (candles)", True), within=WITHIN),
        rule="Chronos Edge's zone rule finds a demand zone (a small base of candles, then a strong move up of at "
             "least 1 x ATR). The first time a later candle's low reaches the top of the zone and the candle closes "
             "above the bottom of the zone, the zone is retested. Zones older than {max_age} candles, or closed "
             "through, are dropped.",
        rule_short="Chronos Edge's zone rule finds a supply zone (a small base, then a strong move down of at least "
                   "1 x ATR). The first time a later candle's high reaches the bottom of the zone and the candle "
                   "closes below the top of the zone, the zone is retested.",
        reuses="tester.py detect_zones (the same zones as Pattern mode)"),
    "ema_cross": dict(
        label="EMA crossover", group="Indicators", kind="event",
        params=dict(fast=P(20, 2, 200, "fast EMA", True), slow=P(50, 3, 400, "slow EMA", True), within=WITHIN),
        rule="EMA({fast}) of closes crosses above EMA({slow}): it was at or below on the previous candle and is "
             "above on this one.",
        rule_short="EMA({fast}) crosses below EMA({slow}).",
        reuses="strategies.py EMA crossover detector"),
    "rsi_cross": dict(
        label="RSI crosses a level", group="Indicators", kind="event",
        params=dict(period=P(14, 2, 100, "RSI period", True), level=P(30, 5, 50, "level"), within=WITHIN),
        rule="RSI({period}) (Wilder's smoothing) crosses up through {level}: at or below {level} on the previous "
             "candle, above it on this one. With 30 this is the classic exit from oversold.",
        rule_short="RSI({period}) (Wilder's smoothing) crosses down through {mirror} (100 - {level}): at or above "
                   "{mirror} on the previous candle, below it on this one. With 30 this is the classic exit from "
                   "overbought (70).",
        reuses="new: textbook RSI"),
    "rsi_side": dict(
        label="RSI above / below a level", group="Indicators", kind="state",
        params=dict(period=P(14, 2, 100, "RSI period", True), level=P(50, 5, 95, "level")),
        rule="RSI({period}) is above {level} on the closed candle.",
        rule_short="RSI({period}) is below {mirror} (100 - {level}) on the closed candle.",
        reuses="new: textbook RSI"),
    "macd_cross": dict(
        label="MACD crosses its signal line", group="Indicators", kind="event",
        params=dict(fast=P(12, 2, 100, "fast EMA", True), slow=P(26, 3, 200, "slow EMA", True),
                    signal=P(9, 2, 50, "signal EMA", True), within=WITHIN),
        rule="MACD line = EMA({fast}) - EMA({slow}) of closes; signal line = EMA({signal}) of the MACD line. The "
             "MACD line crosses above the signal line.",
        rule_short="The MACD line (EMA({fast}) - EMA({slow})) crosses below its EMA({signal}) signal line.",
        reuses="new: textbook MACD"),
    "macd_side": dict(
        label="MACD above / below zero", group="Indicators", kind="state",
        params=dict(fast=P(12, 2, 100, "fast EMA", True), slow=P(26, 3, 200, "slow EMA", True)),
        rule="The MACD line (EMA({fast}) - EMA({slow}) of closes) is above zero on the closed candle.",
        rule_short="The MACD line (EMA({fast}) - EMA({slow})) is below zero on the closed candle.",
        reuses="new: textbook MACD"),
    "supertrend_flip": dict(
        label="Supertrend turns", group="Indicators", kind="event",
        params=dict(period=P(10, 2, 100, "ATR period", True), mult=P(3.0, 0.5, 10.0, "ATR multiplier"),
                    within=WITHIN),
        rule="Supertrend({period}, {mult}): bands at (high + low) / 2 -/+ {mult} x ATR({period}), each band only "
             "moving in the trend's favour. The trend turns up when a candle closes above the upper band.",
        rule_short="Supertrend({period}, {mult}) turns down: a candle closes below the lower band.",
        reuses="new: textbook Supertrend"),
    "supertrend_dir": dict(
        label="Supertrend direction", group="Indicators", kind="state",
        params=dict(period=P(10, 2, 100, "ATR period", True), mult=P(3.0, 0.5, 10.0, "ATR multiplier")),
        rule="Supertrend({period}, {mult}) is in an uptrend on the closed candle.",
        rule_short="Supertrend({period}, {mult}) is in a downtrend on the closed candle.",
        reuses="new: textbook Supertrend"),
    "htf_trend": dict(
        label="Higher-timeframe trend agrees (4h)", group="Trend filter", kind="state",
        params=dict(need_trending=P(0, 0, 1, "also require a trending market (1 = yes)", True)),
        rule="On the last 4h candle closed at this candle's close: the 4h close is above its EMA(50) and the EMA(50) "
             "is higher than 5 closed 4h candles earlier (bullish). Same tags as the Market conditions panel.",
        rule_short="On the last 4h candle closed at this candle's close: the 4h close is below its EMA(50) and the "
                   "EMA(50) is lower than 5 closed 4h candles earlier (bearish). Same tags as the Market conditions "
                   "panel.",
        reuses="conditions.py direction and trend tags (closed 4h candles only)"),
}
UNAVAILABLE = {
    "vwap": dict(label="VWAP", reason="Needs traded volume. The candles Chronos Edge loads (MFP, Binance, OKX, Bybit "
                                      "and the other backups) are stored without volume, so a real VWAP cannot be "
                                      "calculated. It is left out rather than faked."),
}
STOPS = {
    "atr": dict(label="ATR from entry", mult=P(1.5, 0.1, 10.0, "x ATR(14)"),
                text="Stop {mult} x ATR(14) {dir} the signal close."),
    "candle": dict(label="Beyond the signal candle", mult=P(0.25, 0.0, 5.0, "extra x ATR(14)"),
                   text="Stop {mult} x ATR(14) {dir} the signal candle's {ext}."),
}
GROUP_ORDER = ["Price action", "Indicators", "Trend filter"]


# ---------------------------------------------------------------- validation
def _num(v, spec, where):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{where} must be a number") from None
    if x != x or not spec["lo"] <= x <= spec["hi"]:
        raise ValueError(f"{where} must be between {spec['lo']:g} and {spec['hi']:g}")
    if spec["integer"]:
        if x != int(x):
            raise ValueError(f"{where} must be a whole number")
        return int(x)
    return round(x, 6)


def clean_condition(c):
    if not isinstance(c, dict):
        raise ValueError("each condition must be an object")
    cid = str(c.get("id") or "")
    if cid in UNAVAILABLE:
        raise ValueError(f"{UNAVAILABLE[cid]['label']} is not available: {UNAVAILABLE[cid]['reason']}")
    if cid not in CATALOGUE:
        raise ValueError(f"unknown condition '{cid}'")
    spec = CATALOGUE[cid]
    raw = c.get("params") or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{spec['label']}: params must be an object")
    out = {}
    for k in raw:
        if k not in spec["params"]:
            raise ValueError(f"{spec['label']}: unknown setting '{k}'")
    for k, ps in spec["params"].items():
        out[k] = _num(raw.get(k, ps["default"]), ps, f"{spec['label']}: {ps['label']}")
    if cid in ("ema_cross", "macd_cross", "macd_side") and out["fast"] >= out["slow"]:
        raise ValueError(f"{spec['label']}: the fast EMA must be shorter than the slow EMA")
    return dict(id=cid, params=out)


def clean_stop(s):
    s = s or {}
    if not isinstance(s, dict):
        raise ValueError("stop must be an object")
    typ = str(s.get("type") or "atr")
    if typ not in STOPS:
        raise ValueError("stop type must be 'atr' or 'candle'")
    ps = STOPS[typ]["mult"]
    return dict(type=typ, mult=_num(s.get("mult", ps["default"]), ps, "stop distance"))


def clean_spec(d):
    """Canonical rule set (defaults filled, numbers checked). Raises ValueError."""
    if not isinstance(d, dict):
        raise ValueError("rules must be an object")
    join = str(d.get("join") or "and").lower()
    if join not in JOINS:
        raise ValueError("join must be 'and' or 'or'")
    items = d.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("add at least one condition")
    out, n, groups = [], 0, 0
    for it in items:
        if isinstance(it, dict) and "items" in it:
            groups += 1
            gj = str(it.get("join") or "and").lower()
            if gj not in JOINS:
                raise ValueError("a group's join must be 'and' or 'or'")
            sub = it.get("items")
            if not isinstance(sub, list) or not sub:
                raise ValueError("a group needs at least one condition")
            if any(isinstance(x, dict) and "items" in x for x in sub):
                raise ValueError("groups cannot be nested more than one level")
            cs = [clean_condition(x) for x in sub]
            n += len(cs)
            out.append(cs[0] if len(cs) == 1 else dict(join=gj, items=cs))
        else:
            out.append(clean_condition(it))
            n += 1
    if n > MAX_CONDITIONS:
        raise ValueError(f"use at most {MAX_CONDITIONS} conditions")
    if groups > MAX_GROUPS:
        raise ValueError(f"use at most {MAX_GROUPS} groups")
    return dict(join=join, items=out, stop=clean_stop(d.get("stop")))


def leaves(spec):
    for it in spec["items"]:
        if "items" in it:
            yield from it["items"]
        else:
            yield it


def fingerprint(obj):
    """Short settings id: the same settings always give the same id."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- plain words
def condition_text(c, side):
    spec = CATALOGUE[c["id"]]
    p = c["params"]
    tpl = spec["rule"] if side == "long" else spec["rule_short"]
    vals = {k: (f"{v:g}" if isinstance(v, float) else v) for k, v in p.items()}
    if "level" in p:
        vals["mirror"] = f"{100 - p['level']:g}"
    txt = tpl.format(**vals)
    if c["id"] == "htf_trend":
        txt = txt.replace(" Same tags", (" The 4h market must also be trending: efficiency ratio over the last 20 "
                                         "closed 4h candles of 0.30 or more." if p["need_trending"] else "")
                          + " Same tags")
    if spec["kind"] == "event" and p.get("within", 1) > 1:
        txt += f" Counts as true on that candle and the next {p['within'] - 1}."
    return f"{spec['label']}: {txt}"


def stop_text(stop, side):
    s = STOPS[stop["type"]]
    return s["text"].format(mult=f"{stop['mult']:g}", dir="below" if side == "long" else "above",
                            ext="low" if side == "long" else "high")


def describe(spec, side, tf, rr, max_hold="7d"):
    """The rule set in plain words, as shown for confirmation before a test runs."""
    word = {"and": "ALL", "or": "ANY"}
    lines = [f"Go {side.upper()} when {word[spec['join']]} of these {'are' if spec['join'] == 'and' else 'is'} true "
             f"on a closed {tf} candle:"]
    for k, it in enumerate(spec["items"], 1):
        if "items" in it:
            lines.append(f"{k}. {word[it['join']]} of:")
            for j, c in enumerate(it["items"]):
                lines.append(f"   {chr(97 + j)}) {condition_text(c, side)}")
        else:
            lines.append(f"{k}. {condition_text(it, side)}")
    if len(spec["items"]) == 1 and "items" not in spec["items"][0]:
        lines[0] = f"Go {side.upper()} when this is true on a closed {tf} candle:"
    lines.append("A trade is signalled on the candle where the rules turn true (they were not true on the candle "
                 "before). Only one trade is open at a time.")
    lines.append(f"Entry at market when the signal candle closes (filled at the next candle's open, plus slippage). "
                 f"{stop_text(spec['stop'], side)}")
    mh = "no time stop" if str(max_hold).lower() == "none" else f"time stop after {max_hold}"
    lines.append(f"One take-profit at {rr:g}R (the whole position). No partial exits. Fees and slippage as in every "
                 f"Chronos Edge test; {mh}.")
    return lines


# ---------------------------------------------------------------- indicators (closed candles only)
def rsi_series(c, n=14):
    """Wilder's RSI. out[i] uses closes 0..i."""
    out = [None] * len(c)
    if len(c) <= n:
        return out
    g = [max(0.0, c[i] - c[i - 1]) for i in range(1, len(c))]
    l = [max(0.0, c[i - 1] - c[i]) for i in range(1, len(c))]
    ag, al = sum(g[:n]) / n, sum(l[:n]) / n
    for i in range(n, len(c)):
        if i > n:
            ag = (ag * (n - 1) + g[i - 1]) / n
            al = (al * (n - 1) + l[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def macd_series(c, fast=12, slow=26, signal=9):
    ef, es = T.ema_series(c, fast), T.ema_series(c, slow)
    line = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
    first = next((i for i, v in enumerate(line) if v is not None), None)
    sig = [None] * len(c)
    if first is not None:
        s = T.ema_series(line[first:], signal)
        sig[first:] = s
    return line, sig


def supertrend_series(bars, period=10, mult=3.0):
    """Direction +1 (up) / -1 (down) / None per closed candle. Standard final-band rules."""
    n = len(bars)
    atr = T.atr_series(bars, period)
    d = [None] * n
    up = dn = None
    prev_c = None
    for i, b in enumerate(bars):
        a = atr[i]
        if a is None:
            prev_c = b[4]
            continue
        hl2 = (b[2] + b[3]) / 2
        bu, bd = hl2 + mult * a, hl2 - mult * a
        if up is None:
            up, dn = bu, bd
            d[i] = 1 if b[4] > hl2 else -1
            prev_c = b[4]
            continue
        up = bu if (bu < up or prev_c > up) else up
        dn = bd if (bd > dn or prev_c < dn) else dn
        pd = d[i - 1] if d[i - 1] is not None else -1
        if pd == -1:
            d[i] = 1 if b[4] > up else -1
        else:
            d[i] = -1 if b[4] < dn else 1
        prev_c = b[4]
    return d


# ---------------------------------------------------------------- condition evaluation
def _rule_events(bars, atr, rule, params, sgn):
    import strategies as R
    return {s[0] for s in R.signals(bars, atr, rule, R.clean_params(rule, params), sgn)}


def _fvg_retest(bars, atr, p, sgn):
    h = [b[2] for b in bars]
    lo = [b[3] for b in bars]
    c = [b[4] for b in bars]
    ev, gaps = set(), []
    for i in range(len(bars)):
        keep = []
        for k, near, far in gaps:  # gaps formed on earlier candles only
            if i - k > p["valid_bars"]:
                continue
            touched = lo[i] <= near if sgn == 1 else h[i] >= near
            closed_through = c[i] <= far if sgn == 1 else c[i] >= far
            if touched and not closed_through:
                ev.add(i)
                continue  # used once
            if closed_through:
                continue
            keep.append((k, near, far))
        gaps = keep
        if i >= 2 and atr[i] is not None:  # a gap completed by this candle can be retested from the next one
            gap = lo[i] - h[i - 2] if sgn == 1 else lo[i - 2] - h[i]
            if gap > 0 and gap >= p["min_gap_atr"] * atr[i]:
                gaps.append((i, lo[i], h[i - 2]) if sgn == 1 else (i, h[i], lo[i - 2]))
    return ev


def _zone_retest(bars, atr, p, sgn, step):
    zones = T.detect_zones(bars, atr, "long" if sgn == 1 else "short", step, **T.ZONE_DEFAULTS)
    h = [b[2] for b in bars]
    lo = [b[3] for b in bars]
    c = [b[4] for b in bars]
    ev = set()
    for z in zones:
        k = z["idx"]  # confirmed at the close of candle k; usable from candle k + 1
        for i in range(k + 1, min(len(bars), k + 1 + p["max_age"])):
            touched = lo[i] <= z["proximal"] if sgn == 1 else h[i] >= z["proximal"]
            through = c[i] <= z["distal"] if sgn == 1 else c[i] >= z["distal"]
            if touched:
                if not through:
                    ev.add(i)
                break  # fresh zones only: the first touch decides
    return ev


def _spread(ev, n, within):
    act = [False] * n
    for i in ev:
        for j in range(i, min(n, i + within)):
            act[j] = True
    return act


def evaluate(cond, bars, atr, sgn, step, base=None, cache=None):
    """Boolean per closed candle. Value i reads candles 0..i only (4h tags: 4h candles closed by candle i's close)."""
    cid, p = cond["id"], cond["params"]
    n = len(bars)
    c = [b[4] for b in bars]
    cache = cache if cache is not None else {}
    if cid == "liquidity_sweep":
        ev = _rule_events(bars, atr, "liquidity_sweep", dict(lookback=p["lookback"], stop_atr=0), sgn)
    elif cid == "breakout":
        ev = _rule_events(bars, atr, "breakout", dict(lookback=p["lookback"]), sgn)
    elif cid == "ema_cross":
        ev = _rule_events(bars, atr, "ema_cross", dict(fast=p["fast"], slow=p["slow"]), sgn)
    elif cid == "fvg_retest":
        ev = _fvg_retest(bars, atr, p, sgn)
    elif cid == "zone_retest":
        ev = _zone_retest(bars, atr, p, sgn, step)
    elif cid == "rsi_cross":
        r = cache.setdefault(("rsi", p["period"]), rsi_series(c, p["period"]))
        lvl = p["level"] if sgn == 1 else 100 - p["level"]
        ev = {i for i in range(1, n) if r[i] is not None and r[i - 1] is not None
              and ((sgn == 1 and r[i - 1] <= lvl < r[i]) or (sgn == -1 and r[i - 1] >= lvl > r[i]))}
    elif cid == "rsi_side":
        r = cache.setdefault(("rsi", p["period"]), rsi_series(c, p["period"]))
        lvl = p["level"] if sgn == 1 else 100 - p["level"]
        return [r[i] is not None and ((r[i] > lvl) if sgn == 1 else (r[i] < lvl)) for i in range(n)]
    elif cid == "macd_cross":
        line, sig = cache.setdefault(("macd", p["fast"], p["slow"], p["signal"]),
                                     macd_series(c, p["fast"], p["slow"], p["signal"]))
        ev = set()
        for i in range(1, n):
            if None in (line[i], sig[i], line[i - 1], sig[i - 1]):
                continue
            a0, a1 = line[i - 1] - sig[i - 1], line[i] - sig[i]
            if (sgn == 1 and a0 <= 0 < a1) or (sgn == -1 and a0 >= 0 > a1):
                ev.add(i)
    elif cid == "macd_side":
        line, _ = cache.setdefault(("macd", p["fast"], p["slow"], 9), macd_series(c, p["fast"], p["slow"], 9))
        return [line[i] is not None and ((line[i] > 0) if sgn == 1 else (line[i] < 0)) for i in range(n)]
    elif cid in ("supertrend_flip", "supertrend_dir"):
        d = cache.setdefault(("st", p["period"], p["mult"]), supertrend_series(bars, p["period"], p["mult"]))
        if cid == "supertrend_dir":
            return [d[i] == sgn for i in range(n)]
        ev = {i for i in range(1, n) if d[i] == sgn and d[i - 1] == -sgn}
    elif cid == "htf_trend":
        import conditions as C
        ctx = cache.get("ctx4h")
        if ctx is None:
            ctx = cache["ctx4h"] = C.Context(base if base is not None else bars)
        want = "bullish" if sgn == 1 else "bearish"
        out = []
        for b in bars:
            tg = ctx.tag(b[0] + step)
            ok = tg["bias"] == want and (not p["need_trending"] or tg["trend"] == "trending")
            out.append(ok)
        return out
    else:
        raise ValueError(f"unknown condition '{cid}'")
    return _spread(ev, n, p.get("within", 1))


def combine(join, vals):
    """AND / OR of equal-length boolean lists."""
    if not vals:
        return []
    f = all if join == "and" else any
    return [f(v[i] for v in vals) for i in range(len(vals[0]))]


def truth(spec, bars, atr, sgn, step, base=None):
    cache, top = {}, []
    for it in spec["items"]:
        if "items" in it:
            top.append(combine(it["join"], [evaluate(c, bars, atr, sgn, step, base, cache) for c in it["items"]]))
        else:
            top.append(evaluate(it, bars, atr, sgn, step, base, cache))
    return combine(spec["join"], top)


def signals(bars, atr, spec, sgn, step, base=None):
    """[(i, 'market', entry, sl, None, meta)] like strategies.signals: a signal on the candle the rules turn true."""
    ok = truth(spec, bars, atr, sgn, step, base)
    st = spec["stop"]
    out = []
    for i in range(1, len(bars)):
        if not ok[i] or ok[i - 1] or atr[i] is None:
            continue
        c = bars[i][4]
        if st["type"] == "atr":
            sl = c - sgn * st["mult"] * atr[i]
        else:
            ext = bars[i][3] if sgn == 1 else bars[i][2]
            sl = ext - sgn * st["mult"] * atr[i]
        if (c - sl) * sgn <= 0:
            continue
        out.append((i, "market", c, sl, None, dict(builder=True)))
    return out


def catalogue_public():
    groups = []
    for g in GROUP_ORDER:
        items = [dict(id=k, label=v["label"], kind=v["kind"], rule=v["rule"], rule_short=v["rule_short"],
                      reuses=v["reuses"], params={pk: dict(pv) for pk, pv in v["params"].items()})
                 for k, v in CATALOGUE.items() if v["group"] == g]
        groups.append(dict(group=g, items=items))
    return dict(groups=groups, unavailable=[dict(id=k, **v) for k, v in UNAVAILABLE.items()],
                stops={k: dict(label=v["label"], mult=dict(v["mult"]), text=v["text"]) for k, v in STOPS.items()},
                max_conditions=MAX_CONDITIONS, max_groups=MAX_GROUPS)
