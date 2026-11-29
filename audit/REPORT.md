# BOT TOWER — FULL AUDIT REPORT
**Date:** 2026-11-29 · **Repo:** github.com/mypropertyinvestments/bot-tower
**Method:** 5 automated levels × 315 bots + 3-agent adversarial classroom + no-lookahead replay

> **Revision note.** This report is v2. The first run graded **C** and failed L2 with 24 dead
> bots. Two of the classroom agents then found the actual root cause — a generator bug that made
> all 315 descriptions empty strings. After fixing that (plus 9 further defects) all levels pass
> and the tower is materially different from what was first audited. The replay verdict did
> **not** improve, and §7 says so plainly.

---

## 1. BOTTOM LINE

**The machine works. The edge does not exist yet.**

Every bot now validates, executes, and produces real output — 315/315 across all five levels,
where the first run had 24 hard failures. That is a genuine pass, earned by fixing real bugs,
not by loosening the test.

But passing "does it run" is not "does it make money", and the honest answer to the second
question is still **no**. In a 10-session replay the tower lost **−0.56% per trade** against a
**−0.38%** long-only baseline: it is a losing strategy in that window, and it lost *more* than
doing nothing.

**Grade: B−. Production-ready plumbing, prototype-grade strategy. Safe to run on paper,
not ready for conviction capital.**

---

## 2. LEVEL-BY-LEVEL (automated, `audit/results.json`)

| Level | What it tests | Run 1 | Final |
|---|---|---|---|
| L0 schema | 315 YAMLs parse; required fields; valid engine + mode; origin link | 315 ✅ | 315 ✅ |
| L1 engines | All 12 engines' `check()` against live endpoints | 12 ✅ | 12 ✅ |
| L2 profiles | **Every bot executed for real**, isolated state, 8 workers | **291 / 24 ❌** | **315 ✅** |
| L3 safety | Six non-negotiable invariants | 6 ✅ | 6 ✅ |
| L4 CLI | `doctor` / `list` / `run` / `cron-gen` contracts | 4 ✅ | 4 ✅ |

**VERDICT: PASS** — L2 climbed 291 → 308 → 315 as each defect below was fixed.

### Safety invariants, all holding
No live Alpaca endpoint anywhere · paper endpoint only in `core/alpaca.py` · research mode
cannot order (`SafetyError`) · all 34 "trades-on-its-own" bots downgraded to `you-approve` ·
riskgate vetoes a 10× no-stop spec · fire-once blocks re-fire.

---

## 3. WHAT THE CLASSROOM FOUND (the root cause)

Three adversarial agents ran in parallel: D1 code/runtime, D2 claims/safety, D3 strategy/data.

**D3 found the single bug behind almost everything else:** `tools/gen_profiles.py` parsed
`<p class="gb-desc">`, but the live page emits `class="gb-about"`. **All 315 description fields
were empty strings.** Every purpose-aware branch in the generator then ran on `""` and collapsed
to one hardcoded default per floor. That produced, exactly:

- 17/17 technicals bots with `rules: []` → all emitted the identical `"no signal"`
- 78/78 stocks bots with `ciks: []` → all returned zero filings
- 53/53 news bots pointed at one Fed press feed (12 crypto and 14 AI bots getting central-bank
  consumer-credit notices; `btc-morning-briefing` receiving no price, ETF or derivatives data)
- 94/94 options + forex + crypto bots all requesting **SPY**
- 14/14 prediction bots with `search: ''` → same five unfiltered markets
- 315/315 `schedule: ''` → `cron-gen` emitted a header and **zero jobs**
- **9 distinct source payloads across 315 bots**

D2 independently confirmed the diversity collapse and added: three profiles were named `.yaml`
(dotfiles, invisible to `glob`), and the "no live endpoint" safety property, while true, is one
deleted line away from false — it is absent-code, not a runtime guard.

D2 also verified provenance held up: all 315 carry `origin.author` and a real `x.ai/bot` link,
and the profiles are genuinely derived from the directory, not fabricated.

---

## 4. FIXES APPLIED

| # | Sev | Defect | Fix | Verified |
|---|---|---|---|---|
| 1 | **[FATAL]** | `from core import marketdata` in two engines — breaks whenever repo root is off `sys.path`; killed 24 bots | `core/__init__.py` + try/except flat-import fallback + root on `sys.path` | 24 → 0 failures |
| 2 | **[FATAL]** | Generator read a selector that no longer exists → 315 empty descriptions | `tools/rebuild_catalog.py` reads `gb-about`; **314/315 descriptions recovered** | non-empty on all but 1 |
| 3 | **[FATAL]** | `backtest`/`detector` read keys at top level, generator wrote them under `source` | accept either location; hoist payload for all engines | KeyError gone |
| 4 | **[HIGH]** | `detector` expected `type:`, generator wrote `indicator:`; only 5 legacy rule types existed | rewrote detector: 10 indicator families (RSI, MACD, BB, EMA pullback/cross, range break, S/R, VWAP, volume) with `_period()` parsing ("9 EMA" → period 9) | real signals fire |
| 5 | **[HIGH]** | Fire-once tags never expired — a setup could be suppressed forever | `TOWER_COOLDOWN_H` (default 6h) with mtime-expiry; `suppressed` reported separately | expiry test passes |
| 6 | **[HIGH]** | All 78 stocks bots had empty CIKs | built `tools/cik_map.json` from SEC's own `company_tickers.json` (**9,867 tickers**) | every stock bot has a real CIK |
| 7 | **[HIGH]** | Options/forex/crypto all on SPY; no FX or crypto routing | purpose-aware source: real asset per bot (BTC/ETH/SOL…), real pair (EURUSD/GC=F…), option intent | 16 assets, 37 tickers |
| 8 | [MED] | News floors all on one Fed feed; AI branch pointed at TechCrunch `/feed/` which returns **403** | topic-matched live feeds (cointelegraph, coindesk, OpenAI news, MIT AI, DJ markets, Fed monetary) | 4 feeds spread |
| 9 | [MED] | 315 schedules empty → `cron-gen` emitted nothing | per-floor cron schedules assigned | `cron-gen` emits 315 jobs |
| 10 | [MED] | Indicator names became tickers ("9 EMA" → `EMA`) | `NOT_TICKER` blacklist (EMA/SMA/RSI/MACD/VWAP/AI/USD…) | symbols valid |
| 11 | [LOW] | No timestamp-preserving bar accessor | `marketdata.yahoo_ohlc()` | replay works |

**Result:** distinct source payloads **9 → 143**.

---

## 5. SAFETY & CLAIMS — WHAT IS ACTUALLY TRUE

| Claim | Verdict |
|---|---|
| "paper-only, no live endpoint anywhere" | **TRUE** — and now tested at L3, but it is absent-code, not a guard |
| "nothing trades without human approval" | **OVERSTATED** — 19 profiles are `mode: paper` and *will* place unattended paper orders. There is no size cap and **no stop-loss in the order path**. |
| "315 bots" | **TRUE as profiles, OVERSTATED as strategies** — 143 distinct configs, not 315 strategies; several near-duplicates (three Warren Buffett profiles) |
| "12 engines cover the tower" | **TRUE mechanically, PARTIALLY false by purpose** — there is still **no options-chain and no FX engine**; both floors fall back to equity quotes |
| "anyone can clone and run it" | **TRUE** (verified via a real fresh clone + zip fetch), requires Python 3.9+ and pyyaml |

---

## 6. THE 3-DAY / 10-DAY REPLAY (`audit/simulation.json`)

No lookahead: bars cut at each session open, signals scored against the realized next 6 hours,
round-trip costs 0.13% charged both ways.

**3-day, 17 rule sets × 8 symbols:** 38 trades, 50.0% win rate, **+0.604%/trade**, +22.97%
aggregate, baseline +0.734%/trade → 0 of 38 beat holding.

**10-day (the honest sample):** 105 trades, **41.0% win rate**, **−0.557%/trade**,
−58.4% aggregate, baseline −0.382%/trade, **2 of 105 beat baseline**, 10 of 17 rule sets
profitable.

### Why it loses — three structural reasons
1. **It is nearly long-only in a falling tape.** 101 of 105 signals were longs. The compiled rule
   families (`ema_pullback`, `bb_break`, `vwap_cross`, `range_break`) are all long-biased by
   construction; only `rsi` and `ema_cross` can go short, and they rarely did.
2. **Over-trading.** 105 trades over 10 sessions = ~10/day across 8 symbols, paying 0.13% each
   time. At 41% hit rate the costs compound against it.
3. **The strongest 3-day result was a mirage.** `bollinger-bands-bot` and `rsi-indicator-bot`
   showed +25.3% over 3 days — but they fired on the *identical* 6 windows, i.e. they are the
   same RSI-oversold trade counted twice, on a week that bounced.
4. **All 17 firing rule sets produced the same signal on the same windows for stretches** —
   diversity of *profiles* is not yet diversity of *logic*.

**Sample honesty:** 105 trades / 10 sessions is still small, but 41% at negative expectancy is
a real warning, not noise.

---

## 7. WHAT MUST BE TRUE BEFORE THIS IS TRUSTED

1. **Add short-bias rules** so the tower isn't one-directional — the single biggest defect.
2. **Wire stop-loss + take-profit into the order path**; no size cap exists today.
3. **Build real options-chain and FX engines** — those two floors are cosmetically present and
   functionally absent (19 + 2 bots).
4. **De-duplicate rule logic**, not just configs; 17 rule sets behaving as one is not a desk.
5. **Run 60+ sessions**, per rule set, before promoting any bot past `research`.
6. Symbol routing is now spread but **unvalidated against each bot's stated job** — a 13F watcher
   and an 8-K watcher still share default forms.

---

## 8. ARTEFACTS

`audit/results.json` (every level, every bot) · `audit/simulation.json` (all windows) ·
`audit/run_audit.py` · `audit/sim_3day.py` · `d1_code.md` · `d2_claims.md` · `d3_strategy.md` ·
`tools/rebuild_catalog.py` · `tools/build_cik_map.py` · `tools/gen_profiles2.py`

All harnesses are re-runnable:
```bash
python3 audit/run_audit.py                      # 5 levels, all bots
TOWER_COOLDOWN_H=0 REPLAY_DAYS=10 python3 audit/sim_3day.py
```
