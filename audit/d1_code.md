# D1 — CODE & RUNTIME AUDIT
*Classroom agent D1 · 2026-11-29 · findings verified by execution, statuses as of end of audit*

> **Status column** was added by the parent after fixing: ✅ = fixed and covered by a test,
> ⚠️ = accepted risk, still open.

## Verdict

The tower looked healthier than it was. Every safety claim with a test passed by measuring the
wrong thing: `flatten` bypassed the gate entirely and closed real positions in `mode=research`,
`_gate` string-matched mode so `"Research"`, `"RESEARCH"`, `"research "` and `""` all silently
fell through to a live order, and the broker gate was *never exercised in production* because
0 of 315 profiles declared `actions:` and 0 used `engine: alpaca`. `doctor` printed a green ✅
over an HTTP 401 and still concluded `TOWER OK`. The advertised fee+slippage model was fiction:
entry and exit were both priced `p*(1+slip)` so slippage cancelled to exactly zero P&L. Riskgate
raised `TypeError` on any non-numeric YAML. Fire-once was a `seen()`→`mark()` race and its tag
omitted the symbol. Every filing URL the engine produced was broken.

## Findings

| # | Sev | Finding | Evidence | Status |
|---|---|---|---|---|
| 1 | **[FATAL]** | `you-approve` limit drafts never persisted — dict returned, no `outbox/` write, dies with the process | `alpaca.py:70-72` vs `:61-65` | ✅ `_draft()` shared by both paths and both order funcs |
| 2 | **[FATAL]** | Backtest slippage is a P&L no-op — enter `p*(1+slip)`, exit `p*(1+slip)`; ratio cancels | flat tape, `slip=0.05`, `fee=0` → `final_return_pct 0.0` | ✅ adverse both sides; flat tape 5% slip → −63.2% |
| 3 | **[FATAL]** | Forced-close (line 29) priced `(1-slip)` while equity used `(1+slip)` → `avg_trade_pct -9.524` artefact | `backtest.py:24,27,29` | ✅ both sides now `px_sell` |
| 4 | **[HIGH]** | Mode never normalized → `"Research"` etc. placed real orders | `alpaca.py:53-59` | ✅ `normalize_mode()`, 15 tests, unknown mode raises |
| 5 | **[HIGH]** | `flatten` bypassed the gate, closed positions in research mode | `alpaca.py:99-100` | ✅ blocked in research, tested |
| 6 | **[HIGH]** | Modal claim unreachable — `grep -rl '^actions:' profiles` → 0 | 0/315 | ✅ 17 bots on alpaca with actions+risk |
| 7 | **[HIGH]** | `doctor` false-green: `check()` string always printed with ✅ | `tower.py:36-40`, `alpaca.py:42` | ✅ error words force ❌ + DEGRADED |
| 8 | **[HIGH]** | riskgate crashes on non-numeric YAML; `NaN` passes the leverage cap | `riskgate.py:10,17,18` | ✅ `_num()` coercion; unusable → VETO |
| 9 | **[HIGH]** | Fire-once TOCTOU: `seen()` then `mark()` non-atomic — 4/4 concurrent runs fired | `detector.py:59-60` | ✅ `claim()` with `O_CREAT\|O_EXCL`; 1/8 wins |
| 10 | **[HIGH]** | Fire-once tag omitted symbol — one bot name suppresses another instrument | `detector.py:46` | ✅ tag is `bot.symbol.rule` |
| 11 | **[HIGH]** | Every filing URL broken — `"https://www.sec.gov" + primaryDocument`, no slash, no Archives path | `filings.py:25` → 404 | ✅ `…/Archives/edgar/data/<cik>/<acc>/<doc>` → 200 |
| 12 | **[HIGH]** | All 78 filings profiles structurally empty (`ciks: []`) | grep → 78/78 | ✅ SEC CIK map, 9,867 tickers |
| 13 | [MED] | RSI returns 99.99 on a flat series (1e9 div-guard), not 50 | `detector.py:22` | ✅ flat → 50.0, tested |
| 14 | [MED] | Detector crashes on <14 bars (`f"{None:.1f}"`) | `detector.py:52` | ✅ guarded, reports `rsi n/a` |
| 15 | [MED] | Unknown rule type silently returned "no signal" | `detector.py:63` | ✅ now `UNKNOWN RULE <t>` |
| 16 | [MED] | Progress line corrupts stdout — JSON starts on the `▶ running` line, `\| jq` fails | `tower.py:59` | ✅ progress → stderr |
| 17 | [MED] | Batch aborts on first crash | `tower.py:54-78` | ✅ per-profile try/except |
| 18 | [MED] | Outbox draft collision via `int(time.time())` (2 drafts → 1 file) | `alpaca.py:64` | ✅ `time_ns` + seq; 5/5 distinct |
| 19 | [MED] | Journal breaks on `/` in a bot name; scorecard dies on a corrupt line | `journal.py:9` | ✅ `_safe()` + blank-line guard |
| 20 | [MED] | `predict.polymarket` never returns "no match" — garbage query = top-5 by volume | `predict.py:21` | ⚠️ open (search is client-side only) |
| 21 | [MED] | desk tally miscounts: BULL only if `BEAR` absent, so "BULL, but…BEAR" scores BEAR | `desk.py:34-36` | ✅ parses the `bias` token |
| 22 | [MED] | 315 profiles were 9 cloned blocks; 293 payloads byte-identical | — | ✅ 143 distinct |
| 23 | [MED] | No retry/backoff/429 anywhere in `core/` | grep → 0 | ⚠️ open |
| 24 | [LOW] | `./.env` first in `ENV_CANDIDATES`; parser keeps quotes and inline comments | `alpaca.py:9` | ⚠️ open |
| 25 | [LOW] | `tower.py list \| head` → `BrokenPipeError` traceback (a documented command) | `tower.py:93` | ✅ clean exit 0 |
| 26 | [LOW] | `python3 -m pytest tests/ -q` (documented) fails — pytest absent | — | ✅ 15 pass |
| 27 | [LOW] | README quickstart paths don't exist (`profiles/floor07_stocks`, `edgar-watch.yaml`) | `README.md:57` | ✅ real paths |

## Math that was honest (unchanged)

No lookahead: the strategy sees `closes[i]` and executes at `closes[i+1]`. Drawdown sign correct.
Equity compounds correctly across round trips. Those three properties were already right and
the fixes kept them right.

## Note on the caps

50 API calls were not enough to finish; this file is written by the parent from the agent's
verified summary rather than by the agent itself.
