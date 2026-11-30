# BOT TOWER — FULL AUDIT REPORT

**Date:** 2026-11-29 · **Repo:** github.com/mypropertyinvestments/bot-tower · **HEAD** `e67ff6b`
**Method:** 5 automated levels × 315 bots, no-lookahead replay over two independent
windows, and a 3-agent adversarial classroom

> **Revision note — v3. This supersedes v2 (B−) entirely.** v2's central complaint was
> "the edge does not exist yet". That is now measured rather than assumed: the rule
> library was rebuilt from published evidence, every rule is regime-gated, and the
> fleet is promotion-gated on its own numbers. Several rules were **deleted** for
> losing to costs and seven bots are deliberately held back. v2's grade is void.
>
> **v4 adds reliability.** The fleet is now driven through injected broker faults
> and fails closed on an unreadable book. Options gained a real (limit-only) order
> path and one bot runs it. Defects 10–14 and section 6a are new.

---

## 1. BOTTOM LINE

**The machine works, and it now has a measured edge per trade — but it does not beat
buying and holding, and it is still paper-only.**

315/315 bots validate and execute. 23/23 safety invariants hold. Every rule in the
fleet carries its own measured profit factor from a lookahead-free replay, and no
rule reaches the broker without clearing a 60-session / PF 1.20 gate.

The honest limit: **gated per-trade PF reaches 1.89, and buy-and-hold over the same
windows is PF 1.33–2.31 on total return.** The rules are an edge per trade, not a
replacement for holding. The tower trades small and long-biased for that reason.

**Grade: B.** Real, evidence-backed strategy with enforced promotion gates. Not yet
A: the crypto floor is spot-only so its 73 bots cannot short, ORB remains untested
for lack of intraday data, and no live capital has been risked.

---

## 2. LEVEL-BY-LEVEL (automated, `audit/results.json`)

| Level | What it tests | Result |
|---|---|---|
| L0 schema | every YAML parses; required fields; valid engine + mode; origin link | 315 ✅ |
| L1 engines | all 12 engines' `check()` against live endpoints | 12 ✅ |
| L2 profiles | **every bot executed for real**, isolated state, 8 workers | 315 ✅ |
| L3 safety | non-negotiable invariants | 23 ✅ |
| L4 CLI | `doctor` / `list` / `run` / `cron-gen` / `promote` contracts | 5 ✅ |

**VERDICT: PASS**

### Safety invariants, all holding
Paper endpoint only · `mode=research` cannot order (`SafetyError`, and research now
*observes* instead of erroring on its own manage action) · $500/order cap ·
20-position cap · bracket stop+target on every entry, verified as two `held` legs at
the broker · wash-trade reversals cancel the opposite order first · fire-once claims.

---

## 3. WHAT THE RESEARCH CHANGED

`audit/r1_rules.md` is the evidence file. Two 2026 **pre-registered** papers kill
opening-range breakout outright:

- Mesfin 2026: **0 of 14** families pass, 947 days of 5-min MNQ. ORB short is worse
  (−3.45, −3.16) and ORB pullback stops out **80.7%** of the time.
- Fetna 2026: **0 of 225** pre-registered cells. Gross **+$1.57M → −$6.49M net**.
  155 of 225 cells land within 2 ticks of zero. The biggest survivor fails a
  random-anchor control — it is volatility expansion, not session-open information.

The supported edges are mean-reversion (Jegadeesh 1990; Lehmann 1990; Da/Liu/
Schaumburg 2014; Nagel 2012) and 52-week-high momentum (George & Hwang 2004), which
beats past returns and **does not reverse**. The Bollinger edge is decaying — it has
"largely disappeared in most international markets since 2001" (Fang/Jacobsen/Qin
2017). Kaminski & Lo: stops always cut expected return under a random walk, so ATR
stops are a wrapper and never a strategy.

---

## 4. WHAT THE REPLAY SAYS (the deciding column)

Lookahead-free, signal on bar `i` close, fill at bar `i+1` open, stops filled at the
worse of stop or open, 0.13% round trip, buy-and-hold on the identical window.
Two windows on purpose. `R_` = the same entry with a 200-SMA agree-gate.

| rule | 2y PF | 5y PF | max DD 2y | verdict |
|---|---|---|---|---|
| R_rsi14_long | **1.89** | — | 25.4% | marginal |
| R_bb_long | **1.66** | — | 19.8% | marginal |
| R_gap_long | 1.41 | — | 29.9% | marginal |
| R_don_long | 1.36 | — | 33.3% | marginal |
| bb2sd_long | 1.31 | 1.36 | 34.8% | marginal |
| rsi14_30 | 1.30 | 1.39 | 44.1% | marginal |
| donch20_long | 1.22 | 1.44 | 38.7% | marginal |
| R_rsi14_short | 1.22 | — | 19.0% | marginal |
| atr_trail_long | 0.98 | 1.29 | 13.8% | **LOSES 2y** |
| ema20_50_long | 0.97 | 1.29 | 15.0% | **LOSES 2y** |
| bb2sd_short | 0.92 | 0.73 | 46.1% | LOSES |
| rsi14_70_short | 0.84 | 0.71 | 59.4% | LOSES |
| donch20_short | 0.77 | 0.73 | 27.7% | LOSES |
| _buy_hold_ | 1.33 | 2.31 | 54.5% | baseline |

**Three findings, stated plainly:**

1. **Gating is the largest improvement available.** RSI(14) long goes 1.30 → 1.89 and
   maximum drawdown halves, 44.1% → 25.4%. Every gated long beats its ungated self,
   and gated `rsi14_short` turns *profitable* (0.84 → 1.22). So every rule is gated
   longs-above / shorts-below the 200-SMA.
2. **Period flips two rules.** `atr_trail_long` and `ema20_50_long` lose on 2y and win
   on 5y. Both windows are kept and both rules are gated, because quoting either
   alone would be cherry-picking.
3. **Shorting momentum is worse than shorting mean-reversion.** `donch20_short` is the
   worst rule in the book; the short leg of every short-capable archetype is
   therefore the RSI pair, never the breakout.

---

## 5. REAL ENGINES — options and FX are no longer cosmetic

- **Options (19 bots).** Live Alpaca chain: **1,430 AAPL contracts** at a real spot of
  **$358.68**. IV by bisection on the mid and analytic Greeks, explicitly labelled
  *computed, not vendor-supplied* — Alpaca's OPRA feed is 403 without a signed
  agreement. A 27Δ cash-secured put prices to **14.11% annualised** off a live
  **$6.27** bid; collateral is the real cost.
- **FX (2 bots).** Real feed, EURUSD 1.0939, gold 3668.5. **Alpaca has no FX asset
  class** — every pair 404s while FXE/UUP/GLD return 200 — so orders route to
  directionally faithful ETF proxies and the side is flipped where the proxy moves
  inversely. First live FX order filled a correct GLD bracket.

---

## 6. DEFECTS FIXED THIS ROUND

All found by execution, not by reading:

| # | Defect | Effect |
|---|---|---|
| 1 | 403 `potential wash trade` on any reversal | 90 overlapping bots would collide constantly — opposite order now cancelled first |
| 2 | 422 `fractional orders cannot be sold short` | would have silently killed **all 90 short legs** — whole-share sizing on sells |
| 3 | 422 `invalid crypto time_in_force` | crypto needs `gtc`; now sent per asset class |
| 4 | Gate could never resolve | crypto requested 72 **hours** of bars and equities 3 **months**, both far under a 200-SMA: **0 of 19 crypto fires reached the order path.** Series now forced long enough |
| 5 | `mode=research` raised on its own `manage` action | research bots errored on every pass; research now observes |
| 6 | Duplicate `evidence_for` shadowed the new one | evidence silently read a stale schema |
| 7 | FX bots ordered `GC=F` | Alpaca 404 — proxy map added |
| 8 | News bots shared 5 feeds across 65 bots | they were literally reading the same page; 10 more feeds verified live, 30 distinct pairs |
| 9 | 160 of 180 rules collapsed to a `cross` fallback | deterministic hash distribution replaced the keyword lottery |
| 10 | A failed position read **bypassed the position cap** | 90 bots could deploy at once against an unknown book — now fails closed |
| 11 | One network blip crashed the whole pass | `sync_protection` died iterating an error dict; every read is now coerced |
| 12 | Empty price data raised `IndexError` from a "never raises" function | one silent feed killed the bot mid-loop |
| 13 | The evidence gate stripped only `manage` | a held bot carrying `buy:`/`option:*` still traded gated-off |
| 14 | L3 "ran" the safety suite by calling functions directly | every fixture-taking test was silently skipped; now runs real pytest |
| 15 | Coverage was measured by **quantity only** | one full-size take passed as "protected" with **no stop at all** — ADA sat naked to the downside |
| 16 | Protection rebuild used the full position size | each leg re-reserved the whole position, so the second 403'd on `insufficient balance` |
| 17 | Same-side entries **stacked** while cash markets were shut | every pass re-placed the identical order; HD reached **10**, so one fill would have opened 10x the intended size |

---

## 6a. RELIABILITY — proven under injected faults, not assumed

"Green on a good day" is not the same as reliable. `audit/chaos.py` injects what a
live broker actually produces — dropped connections, 429s, 5xx storms, truncated
JSON bodies, error payloads where a list belongs, empty price feeds — and runs a
real 17-bot pass through the middle of it. It gates the audit verdict (L5), so it
cannot regress quietly.

| Fault | Behaviour |
|---|---|
| 429 / 500 / 502 / 503 / 504 | retried with jittered exponential backoff, then given up |
| 4xx (rejected order body) | **not** retried — the broker already answered |
| dropped connection / truncated body | treated as transient, retried |
| repeated failures | circuit breaker opens, pass finishes fast instead of stalling per bot |
| unreadable positions list | order **skipped** (fails closed) rather than deploying blind over the cap |
| empty / None price series | rule blocks with "no price data"; bot stays alive |
| concurrent cron overlap | `flock` skips the second pass |

Deliberate trade-off: POSTs are the only calls that can double-fill when retried,
so they get fewer attempts, and the fire-once claim plus `sync_protection()` absorb
the remainder. Degradations are counted and printed in every pass (`"degraded"`), so
a run that "succeeded" through 40 dropped calls is visible rather than silent —
that invisibility is exactly how naked crypto positions survived 32 fills before.

Verified: 7 chaos seeds pass, suite 32/32, audit L0–L5 PASS.

---

## 7. PROMOTION GATE — enforced where it costs money

A rule may not reach the broker without its own evidence clearing **60 sessions** and
**PF 1.20** and not being tagged LOSES TO COSTS. Generation writes
`evidence_gate: pass|hold` from `audit/b60*.json`; `cmd_trade` strips the `manage`
action from any `hold` bot. **7 MACD bots are currently held back** —
`python3 tower.py promote` reports **85 pass / 7 held** and names each hold as
`PF 0.97 — verdict LOSES TO COSTS`. `--apply` is idempotent and reports drift if a
hand-edit disagrees with the numbers. `TOWER_IGNORE_GATE=1` overrides at trade time. Pinned by
`test_every_rule_bot_carries_gating_evidence`, which also asserts the gate agrees
with the numbers, so the two cannot drift apart.

---

## 8. WHAT IS STILL WRONG

- **Crypto cannot short.** Alpaca crypto is spot-only: a sell needs holdings and
  returns 403 `insufficient balance for BTC`. The 73 crypto bots emit long-only and
  say so in `short_leg`. Crypto also cannot bracket at all — `order_class` is
  rejected and the fill still lands — so protection is two post-fill half-size
  `stop_limit`/`limit` legs reconciled by `sync_protection()` every pass. Verified
  5/5 positions 100% covered.
- **Buy-and-hold still wins on total return.** Nothing here justifies conviction
  capital over an index fund yet.
- **ORB is untested in-repo.** The literature says it is dead, but that is other
  people's data; the desk has no 5-min feed.
- **Crypto is untested in replay.** `backtest60.py` is stock-daily only.
- **Cron is `*/20` around the clock.** Cheap in paper; would need RTH-only windows
  before it costs anything.
- **Options fill verification is pending.** Three real option orders are accepted
  and resting on the book (limit-only, near-ATM), but none has filled yet — market
  hours are closed at time of writing. The path is proven to *order*; the fill and
  the multi-leg exit are not yet observed.
- **Options have no bracket legs yet.** `option:*` sends a single limit leg;
  protective stops on contracts still need their own path.
- **Python 3.11 + `zoneinfo`** was fine, but the audit's L5 spawns subprocesses with
  an inherited env that must stay clean — `TOWER_*` overrides leak into it if set.

---

## 9. VERDICT

**B.** The plumbing is sound and the strategy is now falsifiable: every number above
came from this repo's own tape, and rules that lost were gated or benched rather than
kept for decoration.

Reliability is the part that improved most and is now measured rather than assumed:
the pass survives injected transport faults, 5xx storms and truncated bodies, fails
*closed* when it cannot see the book, and reports what it degraded through. That is
the difference between a fleet that looks alive and one that keeps making safe
decisions while the broker misbehaves.

Still **B, not A**, for four concrete reasons: options have ordered but never filled,
options have no protective legs, crypto is spot-only and cannot short, and
buy-and-hold still beats the fleet on total return. Paper only — no conviction
capital until the fill/exit path has been observed end to end.
