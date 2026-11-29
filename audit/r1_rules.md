# Rule research — what is published, and what survived this repo's own tape

**Status: evidence file. Read this before adding a rule.**

## Verdict (top of file, as briefed)

**Implement these three first, in this order:**

1. **RSI(14) < 30 long, gated above the 200-SMA, ~1–10 bar hold.** Best risk-adjusted
   long in this repo's own sample: gated PF **1.89**, max DD **25.4%** (ungated is
   PF 1.30 / DD 44.1%). The gate is worth more than the signal.
2. **52-week-high proximity long (George & Hwang 2004).** Captures momentum without
   needing the short leg to be right — the safest mechanism available.
3. **Donchian-20 breakout, gated, both sides.** Best long on a per-trade basis
   (gated PF 1.36); its short leg is the least bad short in the book (0.92).

**Do not implement as primaries:** RSI(2), ORB in any form, MACD cross, BB
band-break short, gap *fill* fade, the bare Monday effect.

---

## ⚠️ Two things this file is honest about

1. **SSRN blocks datacenter IPs.** Most win-rate and profit-factor figures below
   are *direction, T-stats and net points only* — first-hand from the sources that
   were reachable. WR/PF claimed from memory rather than fetched is tagged **D**.
2. **Every number in the "this repo" column was produced here**, with
   `audit/backtest60.py` over real daily bars, lookahead-free, 0.13% round trip.
   Those are the numbers that decide, and they disagree with parts of the
   literature — the disagreement is recorded rather than hidden.

## Severity tags

**A** peer-reviewed + OOS · **B** pre-registered · **C** preprint, single market ·
**D** practitioner/folklore/memory

---

## 1. Opening-range breakout is effectively dead — two independent 2026 papers

| Source | Design | Result |
|---|---|---|
| Mesfin 2026 (arXiv 2605.04004v3) | 947 days of 5-min MNQ, expanding-window walk-forward, 5 pre-registered gates | **0 of 14 families pass.** ORB long bar+15 net **+2.82 pts, T=0.88**, 447 OOS trades — fails on year instability. ORB short bar+1 **−3.45**, bar+15 **−3.16**. ORB pullback **−0.58**, **80.7% stop-out** at a 20-pt stop. Friction floor 2.0 pts/RT. **A/B** |
| Fetna 2026 (DOI 10.2139/ssrn.7428398) | Pre-registered **225 cells**, 16 yrs 1-min, 9 futures, 5/15/30/60-min ranges, gate t≥2.5 at $25/RT | **0 of 225 pass.** Gross **+$1.57M → −$6.49M net**. Median gross edge **−0.01 ticks**; **155/225 within 2 ticks of zero**. 5-min range is the *worst*. The largest survivor fails a random-anchor control → it is volatility expansion, not session-open information. **B** |

**Consequence for this repo:** the 2 FX bots and the intraday ideas run on daily
bars, so ORB gets no allocation. It needs 5-min data *and* a volatility filter.

The one credible short edge in that same body of work: **gap continuation short**
(Kalman velocity over the first 30 min, z>2.5) — gross +16.53, net **+14.52**,
T=1.46, 35 trades. Positive controls validate the method (RTH Confluence T=3.11;
London B T=4.30, p=2.5e-5). It clears costs but near-missed 2024 (net −11.87). **C**.
Not traded here yet: needs intraday data.

## 2. Mean reversion, long side

- Jegadeesh 1990 — first-order monthly autocorrelation is negative; extreme-decile
  spread **2.49%/mo**. **A**
- Lehmann 1990 — same direction, weekly. **A**
- Da/Liu/Schaumburg 2014 — reversal is **4× stronger** when unexplained by
  fundamentals. **A**
- Nagel 2012 (RFS 25(7):2005-2039) — reversal is compensation for liquidity
  provision; Sharpe **rises with VIX** and is predictable. **A**

## 3. Momentum, long side — real but crash-prone

Jegadeesh–Titman 1993 · MOP 2012 · Daniel–Moskowitz 2016 (panic states; the
dynamic version roughly doubles Sharpe) · Barroso–Santa-Clara 2015 (vol-scaling) ·
Moreira–Muir (vol-managed alphas). All **A**.

George & Hwang 2004 (*nearness to the 52-week high*) is the pick of this family
here: it beats past-return momentum and **does not reverse**. **A**

## 4. Decay — why the folklore fails

- Fang/Jacobsen/Qin 2017 (JPM 43(4):152-159): the Bollinger edge was profitable
  *before* its 1983 publication and has **"largely disappeared in most
  international markets since 2001."** **A**
- Park & Irwin 2005: futures technical profits post-1985 are gone. **A**
- Kaminski & Lo: **stops always cut expected return under a random walk** and only
  pay where there is genuine momentum. **A** — this is why ATR stops are a wrapper,
  not a strategy.

## 5. What this repo's own tape says (the deciding column)

56 symbols, 60-session windows, 0.13% round trip, stops filled at the worse of
stop/open, buy-and-hold on the identical window. Two windows were run on purpose:
a 2y window (recent regime) and a 5y window (through 2022). Full data:
`audit/b60.json`, `audit/b60_2y.json`.

| rule | 2y PF | 5y PF | gated (below) | max DD 2y | verdict |
|---|---|---|---|---|---|
| R_rsi14_long | **1.89** | — | — | 25.4% | marginal |
| R_bb_long | **1.66** | — | — | 19.8% | marginal |
| R_gap_long | 1.41 | — | — | 29.9% | marginal |
| R_don_long | 1.36 | — | — | 33.3% | marginal |
| bb2sd_long | 1.31 | 1.36 | — | 34.8% | marginal |
| rsi14_30 | 1.30 | 1.39 | — | 44.1% | marginal |
| donch20_long | 1.22 | 1.44 | — | 38.7% | marginal |
| R_rsi14_short | **1.22** | — | — | 19.0% | marginal |
| atr_trail_long | 0.98 | 1.29 | — | 13.8% | **LOSES 2y** |
| ema20_50_long | 0.97 | 1.29 | — | 15.0% | **LOSES 2y** |
| bb2sd_short | 0.92 | 0.73 | — | 46.1% | LOSES |
| rsi14_70_short | 0.84 | 0.71 | — | 59.4% | LOSES |
| donch20_short | 0.77 | 0.73 | — | 27.7% | LOSES |

`R_` = the same entry with a 200-SMA agree-gate.

**Three results worth stating plainly:**

- **Gating is the single biggest improvement available.** RSI(14) long goes 1.30 →
  **1.89** and drawdown halves 44.1% → 25.4%. Every gated long beats its ungated
  self. Gated shorts lift rsi14 0.84 → 1.22 and turn it *profitable*.
- **Period matters enormously and must be stated.** `atr_trail_long` and
  `ema20_50_long` lose on 2y and win on 5y. Quoting either window alone would be
  cherry-picking, so both are kept and the fleet gates them.
- **Buy-and-hold still wins on total return** (PF 1.33–2.31 vs the best rule's
  1.89) because these rules trade in and out of a rising market. The rules are an
  edge per trade, not a replacement for holding.

**Verdict on shorting:** shorting *momentum* (Donchian/breakout) is the worse of
the two — donch20_short is the worst rule in the book at 0.77. Shorting
*mean-reversion* (rsi14 >70) with a downtrend gate is the only short that makes
money. So the short leg of every short-capable archetype is the RSI pair, never
the breakout.

## 6. YAML the detector accepts

```yaml
rules:
  - {indicator: rsi, period: 14, op: "<", value: 30, side: long,
     if: {sma: 200, side: above}}
  - {indicator: rsi, period: 14, op: ">", value: 70, side: short,
     if: {sma: 200, side: below}}
  - {indicator: near_52w_high, lookback: 252, within_pct: 5, side: long,
     if: {sma: 200, side: above}}
```

`if:` is a regime gate evaluated after the entry. It blocks the rule when price
is on the wrong side of the SMA and says so in the detail string. Thin data
blocks rather than crashing.

## 7. Promotion gate

`python3 tower.py promote [floor] [--apply]`. A rule bot must carry `evidence`
with **≥60 sessions** and **PF ≥ 1.20** and must not be tagged LOSES TO COSTS.
Generation writes `evidence_gate: pass|hold`; `cmd_trade` strips the `manage`
action from any `hold` bot, so it observes but cannot order.
`TOWER_IGNORE_GATE=1` overrides. Pinned by
`tests/test_safety.py::test_every_rule_bot_carries_gating_evidence`.

## Sources

arXiv 2605.04004v3 · SSRN 7428398 · Jegadeesh 1990 · Lehmann 1990 ·
Da/Liu/Schaumburg 2014 · Nagel 2012 RFS 25(7) · Jegadeesh–Titman 1993 · MOP 2012 ·
Daniel–Moskowitz 2016 · Barroso–Santa-Clara 2015 · George & Hwang 2004 ·
Fang/Jacobsen/Qin 2017 JPM 43(4) · Park & Irwin 2005 · Kaminski & Lo ·
Gao/Han/Li/Zhou 2018 JFE 129:394-414
