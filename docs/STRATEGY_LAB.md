# Strategy Lab (Phase 3): Strategy Builder and Edge Discovery

Page: `/lab` (nav: **Strategy Lab**; on phones it sits in **More**). Three tools: **Strategy Builder**, **Edge
Discovery**, and a link to the existing **Compare** view. Code: `builder.py` (conditions, indicators, AND/OR),
`strategy_lab.py` (test runner, curve-fit guard, discovery), `web/app.py` (`/api/lab/*`), `web/static/lab.js`.
Tests: `tests/test_phase3_lab.py`.

No new infrastructure and no AI: a rule set is a small JSON object of catalogue ids, numbers and AND/OR joins
picked in the UI. Nothing is parsed from free text, and Pine Script / MFP Custom Script cannot be pasted in.

## How a rule set is tested

Every run goes through the existing engine (`tester.run_cli`, rule mode, rule `builder`), so fees, swap,
slippage, the conservative same-candle rule (stop wins a tie, take-profit not counted on the fill candle, gaps
through the stop fill at the open), one trade at a time, data provenance and the Edge Score are the same as for
every other Chronos Edge test. Candles come from the usual chain: MFP first, then Binance USDT-M, OKX, Bybit;
anything that is not MFP is labelled "(not MFP data)". No candles are ever invented.

- Conditions are evaluated on **closed** candles of the setup timeframe. The value at candle *i* reads candles
  0..*i* only. The higher-timeframe trend condition reads only 4h candles closed at candle *i*'s close.
- **Event** conditions (a sweep, a crossover, a retest) count as true on the candle they happen and for the next
  `within - 1` candles (default `within` = 3), so two events a candle or two apart can be joined with AND.
- **State** conditions (RSI above 50, Supertrend up, ...) are true while the state holds.
- Conditions are joined with **AND** or **OR**, with one level of groups: for example
  `Sweep AND (RSI cross OR MACD cross)`. Up to 6 conditions and 3 groups.
- A trade is signalled on the candle where the whole rule set **turns true** (it was false on the candle before).
- THEN: long or short. Entry at market when the signal candle closes (filled at the next candle's open, plus
  slippage). Stop is either `mult x ATR(14)` from the signal close, or beyond the signal candle's low (long) /
  high (short) by `mult x ATR(14)`. **One** take-profit at the trader's R multiple for the whole position. No
  TP1/TP2 partials. Time stop as chosen (default 7 days).
- Before a test runs, the rules are shown in plain words with their **settings id**. The trader ticks
  "These are my rules" and only then can run it. The server refuses a test that was not confirmed, or whose
  settings id does not match the rules sent (`/api/lab/build`).
- Short rules are the mirror image of long rules.

## Condition catalogue

### Price action

| Condition | Kind | Settings (default) | Long rule | Short rule | Built on |
| --- | --- | --- | --- | --- | --- |
| Liquidity sweep (`liquidity_sweep`) | event | look-back candles (20), counts for this many candles (3) | A candle trades below the lowest low of the previous 20 candles (where sell stops sit) and closes back above that low. | A candle trades above the highest high of the previous 20 candles and closes back below that high. | strategies.py liquidity_sweep detector |
| Fair value gap retest (`fvg_retest`) | event | minimum gap (x ATR) (0.2), gap stays open for (candles) (12), counts for this many candles (3) | A bullish gap forms when candle 3's low is above candle 1's high by at least 0.2 x ATR(14). Within the next 12 candles, a candle dips into the gap (its low reaches candle 3's low) and closes above the bottom of the gap. Each gap is used once; a close below the gap cancels it. | A bearish gap forms when candle 3's high is below candle 1's low by at least 0.2 x ATR(14). Within the next 12 candles, a candle rallies into the gap (its high reaches candle 3's high) and closes below the top of the gap. Each gap is used once. | strategies.py fair value gap detector (gap formation) |
| Breakout (`breakout`) | event | look-back candles (20), counts for this many candles (3) | A candle closes above the highest high of the previous 20 candles, and the candle before had not. | A candle closes below the lowest low of the previous 20 candles, and the candle before had not. | strategies.py breakout detector |
| Demand / supply zone retest (`zone_retest`) | event | zone stays fresh for (candles) (120), counts for this many candles (3) | Chronos Edge's zone rule finds a demand zone (a small base of candles, then a strong move up of at least 1 x ATR). The first time a later candle's low reaches the top of the zone and the candle closes above the bottom of the zone, the zone is retested. Zones older than 120 candles, or closed through, are dropped. | Chronos Edge's zone rule finds a supply zone (a small base, then a strong move down of at least 1 x ATR). The first time a later candle's high reaches the bottom of the zone and the candle closes below the top of the zone, the zone is retested. | tester.py detect_zones (the same zones as Pattern mode) |

### Indicators

| Condition | Kind | Settings (default) | Long rule | Short rule | Built on |
| --- | --- | --- | --- | --- | --- |
| EMA crossover (`ema_cross`) | event | fast EMA (20), slow EMA (50), counts for this many candles (3) | EMA(20) of closes crosses above EMA(50): it was at or below on the previous candle and is above on this one. | EMA(20) crosses below EMA(50). | strategies.py EMA crossover detector |
| RSI crosses a level (`rsi_cross`) | event | RSI period (14), level (30), counts for this many candles (3) | RSI(14) (Wilder's smoothing) crosses up through 30: at or below 30 on the previous candle, above it on this one. With 30 this is the classic exit from oversold. | RSI(14) (Wilder's smoothing) crosses down through 70 (100 - 30): at or above 70 on the previous candle, below it on this one. With 30 this is the classic exit from overbought (70). | new: textbook RSI |
| RSI above / below a level (`rsi_side`) | state | RSI period (14), level (50) | RSI(14) is above 50 on the closed candle. | RSI(14) is below 50 (100 - 50) on the closed candle. | new: textbook RSI |
| MACD crosses its signal line (`macd_cross`) | event | fast EMA (12), slow EMA (26), signal EMA (9), counts for this many candles (3) | MACD line = EMA(12) - EMA(26) of closes; signal line = EMA(9) of the MACD line. The MACD line crosses above the signal line. | The MACD line (EMA(12) - EMA(26)) crosses below its EMA(9) signal line. | new: textbook MACD |
| MACD above / below zero (`macd_side`) | state | fast EMA (12), slow EMA (26) | The MACD line (EMA(12) - EMA(26) of closes) is above zero on the closed candle. | The MACD line (EMA(12) - EMA(26)) is below zero on the closed candle. | new: textbook MACD |
| Supertrend turns (`supertrend_flip`) | event | ATR period (10), ATR multiplier (3), counts for this many candles (3) | Supertrend(10, 3): bands at (high + low) / 2 -/+ 3 x ATR(10), each band only moving in the trend's favour. The trend turns up when a candle closes above the upper band. | Supertrend(10, 3) turns down: a candle closes below the lower band. | new: textbook Supertrend |
| Supertrend direction (`supertrend_dir`) | state | ATR period (10), ATR multiplier (3) | Supertrend(10, 3) is in an uptrend on the closed candle. | Supertrend(10, 3) is in a downtrend on the closed candle. | new: textbook Supertrend |

### Trend filter

| Condition | Kind | Settings (default) | Long rule | Short rule | Built on |
| --- | --- | --- | --- | --- | --- |
| Higher-timeframe trend agrees (4h) (`htf_trend`) | state | also require a trending market (1 = yes) (0) | On the last 4h candle closed at this candle's close: the 4h close is above its EMA(50) and the EMA(50) is higher than 5 closed 4h candles earlier (bullish). Same tags as the Market conditions panel. | On the last 4h candle closed at this candle's close: the 4h close is below its EMA(50) and the EMA(50) is lower than 5 closed 4h candles earlier (bearish). Same tags as the Market conditions panel. | conditions.py direction and trend tags (closed 4h candles only) |

### Indicator definitions (textbook)

- **EMA(n)**: seeded with the simple average of the first n closes, then `EMA = close x k + EMA_prev x (1 - k)`,
  `k = 2 / (n + 1)` (`tester.ema_series`, the same EMA every other rule uses).
- **RSI(n)**: Wilder's RSI. Average gain and loss over the first n changes, then
  `avg = (avg_prev x (n - 1) + this change) / n`; `RSI = 100 - 100 / (1 + avg gain / avg loss)` (100 when there
  are no losses).
- **MACD(fast, slow, signal)**: MACD line = EMA(fast) - EMA(slow) of closes; signal line = EMA(signal) of the
  MACD line, started at the first candle where the line exists. Defaults 12, 26, 9.
- **Supertrend(period, mult)**: ATR(period) with Wilder smoothing; basic bands at (high + low) / 2 +/- mult x
  ATR. The upper band only moves down (and the lower only up) unless the previous close crossed it. The trend
  turns up when a close is above the upper band and down when a close is below the lower band. Defaults 10, 3.
- **ATR(14)** for stops: Wilder's ATR of the setup timeframe at the signal candle (the same ATR as the other
  rule-based strategies).
- **VWAP: not offered.** VWAP needs traded volume. The candles Chronos Edge loads and caches (MFP and the
  Binance / OKX / Bybit / other backups) are stored without volume, so a real VWAP cannot be calculated. It is
  listed in the builder as unavailable with this reason instead of being approximated. Adding it would mean
  storing volume in every source and the candle cache.

## Curve-fit guard

- The settings are **locked** for the test and shown with a settings id (a hash of side, timeframe, R
  multiple, time stop, slippage and every rule setting). Changing anything gives a new id.
- The test window is split **by time**: the earlier part is the first 2/3 of the window and the later part is
  the last 1/3. Each trade belongs to the part where its signal candle closed. Signals are causal, so the
  earlier part's signals are identical whether or not the later candles exist (tested).
- The result says plainly when the parts disagree ("The later period DISAGREES ... treat the earlier result as
  likely luck or curve-fitting"), when both lose, and when either part has too few trades to compare.
- Optional second market: the same locked settings are run on one other market and shown side by side, with
  its own data source line.
- When a saved strategy is run from the Lab, the result is saved to its history and the page says how many
  different settings ids that strategy has been tested with ("the more versions you try, the more likely the
  best one is luck").
- The existing Edge Score panel's trade-count split (`edge_score.walk_forward`) is still part of the analytics.

## Edge Discovery

- Pick 2 to 4 conditions. The engine runs each alone, every pair, and (with 3 or 4) all of them together,
  each joined with AND, on **the same candles and the same window** (one fixed end time; the candle loader is
  memoised inside the run and every row's data fingerprint is checked).
- **Cap: 4 conditions, so at most 11 combinations** (4 + 6 + 1). On the free server a BTC 1h, 180-day run of
  11 combinations took about 1 second of engine time locally once candles were cached.
- Catalogue default settings are used. Nothing is tuned to the result.
- Table: trades, win rate, expectancy (R after costs), profit factor, max drawdown, t-statistic, Edge Score,
  later-period expectancy and trade count, and flags: too few trades (< 15), small sample (< 30), later period
  disagrees, later period too small, clears the multiple-testing bar.
- **Multiple-testing control**: with K combinations tried, a combination needs a t-statistic of at least the
  one-sided 5% Bonferroni value for K tests (1.64 for 1, 2.45 for 7, 2.61 for 11) before it is called anything
  but noise. A combination is only named as the lead if it also has 30+ closed trades and a positive later
  period. Otherwise the result says "No combination stands out once K tries are accounted for".
- The page says that more conditions usually means fewer trades, and that fewer trades makes a result noisier,
  not better. When a combination looks better per trade than its parts on a small sample, that is called out.

## Strategy library

Builder rule sets are saved to **My strategies** as `setup_type: "builder"` with the rules, side, markets,
timeframe, R multiple, time stop, slippage and settings id. They open from the library with **Open in Strategy
Lab** (`/lab?strategy=ID`), keep their run history (snapshot of the key numbers, Edge Score, later-period status,
settings id, data sources; no candles or trades) and can be duplicated and deleted like any other strategy. They
are not part of the levels-based library compare.
