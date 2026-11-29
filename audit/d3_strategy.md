# D3 — Strategy & Data Audit

Audited at commit `15711c1`, 2026-11-29 12:03 UTC. Repo `/home/hermes/tower/repo`, read-only.
Note: `core/backtest.py`, `core/detector.py`, `core/marketdata.py`, `tower.py` were being patched by
other agents during this audit. Findings below state the state observed and, where a concurrent fix
landed, say so explicitly so the parent can tell fixed from broken.

---

## Overall verdict

**The tower is a well-built skeleton with the analytical layer mostly hollowed out.** Every one of the
12 floors is populated and the transports work — EDGAR, FRED, Polymarket, Yahoo, FRED CSV all answer
— but the *decisions* that would give the bots edge were never filled in. The root cause is a single
generator bug: `tools/gen_profiles.py` parses `<p class="gb-desc">` while the live hft.md page emits
`class="gb-about"`, so **all 315 `description` fields are empty strings**. Every downstream heuristic
(`refine_engine`, `default_source`) then ran on `""` and produced the same hardcoded default for whole
floors. Consequences, all verified by execution, not inspection:

- **17/17 technicals bots have `rules: []`** — the detector is a no-op; all 17 emit the identical string `"no signal"` at the identical price.
- **14/14 prediction bots have `search: ''`** — all 14 return the same 5 unfiltered Polymarket markets.
- **78/78 stocks bots have `ciks: []`** — every one returns zero filings.
- **94/94 bots on 05_options + 09_forex + 08_crypto all request symbol `SPY`** — no forex pair, no option contract, no crypto asset is fetched by name.
- **53/53 news bots point at one single feed** (Federal Reserve press releases), including 12 explicitly crypto-topic and 14 explicitly AI-topic bots.
- **12/12 macro bots use the identical 3 series**; the generator's purpose-aware series logic (`yield`/`inflation`/`m2`/`dollar` keyword map) never fires.
- **315/315 `schedule` fields are `''`** — `tower.py cron-gen` emits a header and zero jobs.

There is also a consistent **config-vs-engine key mismatch** that survives the generator bug: profiles
nest their payload under `source:`, but `detector` reads `p["rules"]`, `riskgate` reads `p["spec"]`,
`backtest` reads `p["strategy"]` at top level. So even *after* rules are authored, the engines miss them
unless the key is hoisted. `backtest` and `detector` got defensive `or`-fallbacks from another agent
mid-audit; `riskgate` has not.

Net: `tower.py doctor` prints `TOWER OK` because every engine's `check()` probes a live endpoint. That
green light is not evidence of analytical output. A bot can pass doctor and still return `no signal`
forever. **Do not read doctor as an all-clear.**

Severity legend: **S1** breaks the bot's stated purpose · **S2** badly degrades signal quality ·
**S3** cosmetic/stale/misleading-but-harmless.

---

## 1. Floor 06_technicals — detector rules are empty, uniformly

**[S1]** `rules` is `[]` in all 17 profiles and lives under `source.rules`, which `detector.run` never
reads (`rules = p.get("rules", [])`). Confirmed on all 17:

```
name                          top-level rules   source.rules
9-ema-pullback-scanner        ABSENT            []
bollinger-bands-bot           ABSENT            []
chart-signals                 ABSENT            []
compression-scanner-grok-bot  ABSENT            []
elliott-wave-pro              ABSENT            []
...17/17 identical
```

Execution proof — every bot returns the same object:

```
BOT MESSAGES: Counter({'no signal': 17})
all 17 identical price?  True
```

Five worked examples of the gap between name and content:

| Profile | Name promises | `rules` as shipped | Indicator computed |
|---|---|---|---|
| `rsi-indicator-bot` | RSI oversold/overbought | `[]` | none |
| `bollinger-bands-bot` | Bollinger bands | `[]` | none |
| `macd-indicator-bot` | MACD cross | `[]` | none |
| `stochastic-indicator-bot` | Stochastic %K/%D | `[]` | none |
| `vwap-indicator-bot` | VWAP deviation | `[]` | none |

**Deeper problem than empty lists:** the engine can only express 5 rule types — `above`, `below`,
`rsi_over`, `rsi_under`, `sma_cross_up`. There is **no Bollinger, no MACD, no stochastic, no VWAP
implementation anywhere in `core/detector.py`**. So 4 of the 5 headline indicator bots above cannot be
honestly configured even once someone writes rules; they would have to be faked as `above`/`below`
price levels. Only `rsi-indicator-bot` maps to a genuine implementation.

Engine correctness where it does exist is fine — with a hoisted rule it fires properly:

```
rules=[{"type":"above","level":100},{"type":"rsi_over","level":10}]
-> "above: 728.32 > 100; rsi_over: RSI 47.7"
```

**[S2]** All 17 hardcode `symbol: SPY`, `range: 3mo` on a `1d` interval. 3 months of daily bars = ~63
points. A 50-period SMA has 13 valid values; RSI(14) is usable but thin. No profile uses an intraday
interval despite six of them being pullback/compression scanners where daily bars are the wrong timescale.

**[S3]** `mode` is `you-approve`/`paper` on 6 bots that can currently never fire, so the approval queue
is guaranteed silent.

---

## 2. Floor 02_backtesting — strategy is valid but degenerately identical

**[S1]** All 7 profiles carry `strategy: {type: sma_cross, params: [20,50]}` under `source.strategy`.
At audit start `backtest.run` did `p["strategy"]` and **all 7 raised `KeyError: 'strategy'`**:

```
FAIL backtest-forensics-lab -> KeyError 'strategy'
... 0 ok / 7 fail of 7
```

A concurrent patch added `spec = p.get("strategy") or src.get("strategy") or {...}`, and all 7 now run.
But the fix exposes the second defect: **[S1] there is exactly one strategy type in the engine.**
`run()` does `if stype == "sma_cross" ... else: strat = buy_hold`. Any other `type` string silently
becomes buy-and-hold with no warning — `strategy_type` is echoed back so it *looks* honoured while the
numbers are a duplicate of the baseline.

All 7 outputs are byte-identical because the config is identical:

```
OK backtest-forensics-lab | strat 3.58 vs B&H 7.02
OK crypto-ablation-lab    | strat 3.58 vs B&H 7.02
... 7/7 identical
```

So **7 bots named "Ablation Lab", "Forensics Lab", "Quant Researcher", "Jim Simons" produce one
number, and the strategy loses to buy-and-hold on every one** (3.58% vs 7.02%, 2 trades, 5.92% DD).
An "ablation lab" that cannot vary a parameter is not an ablation lab. There is no sweep, no
walk-forward, no parameter grid, no per-profile override.

**[S2]** `buy_hold` returns `"long"` at every bar including bar 0, so the baseline enters at the first
bar's next print; the strategy is forced `flat` until `i >= slow`. Not a like-for-like comparison —
the baseline gets 50 extra bars of exposure, inflating its return and flattering the baseline-vs-strategy
delta in a way that makes the strategy look worse than it is.

**[S2]** `costs` is absent from every profile, so the `cost.get("fee", 0.00045)` / slippage defaults apply
silently. Fine as defaults, but nothing records that they were defaulted.

---

## 3. Floor 04_prediction — empty search, and search is local-only anyway

**[S1]** `search: ''` in 14/14. `polymarket()` does `q = search.lower()` then
`if q in ...` — with `q == ''` the substring test is always true, so every bot takes the unfiltered
top-volume list. **All 14 profiles return an identical 5 markets:**

```
04_prediction distinct result sets: 1 of 14 profiles
Will the U.S. invade Iran before 2027?      | 81,930,561
Will Jesus Christ return before 2027?       | 70,101,466
Will LeBron James win the 2028 US Presidential Election? | 55,189,704
```

`war-monitor` gets Iran/Iran-adjacent markets by coincidence of volume ranking, not by configuration;
`kalshi` gets nothing Kalshi-shaped; `forecast-scorekeeper` gets nothing scorekeeper-shaped.

**[S2]** Even a non-empty `search` would be weak: the query is applied *client-side* to only the top
`limit` (default 5) markets already fetched by volume — it is never sent to the gamma API as a
parameter. Proof — a nonsense query falls straight through to the same default list:

```
search="bitcoin"  -> Iran / Jesus / LeBron ...
search="zzzznope" -> Iran / Jesus / LeBron ...
```

So the maximum achievable result set is `limit`, and a valid search term can only *subtract* from it,
never reach deeper into the market universe. Searching anything below rank 5 by volume is impossible.

**[S2]** `yes` is recorded as the raw `outcomePrices` string (e.g. `'["0.31", "0.69"]'`), not parsed to a
number, so nothing downstream can compute yes-probability without re-parsing.

**[S3]** `kalshi.yaml` and `kalshi-bot.yaml` both point `kind: polymarket`. Neither floor touches Kalshi.

**[S2]** Calibration ledger has no resolver: `record_forecast` writes `resolved: None` and nothing ever
sets it, so `calibration()` can only ever return `{"forecasts": n, "resolved": 0}`. The Brier score path
is dead code in practice.

---

## 4. Floor 10_macro — series ids are valid but wrong for the job

**[S2]** The three ids work. Verified live, real values, no 404s:

```
DGS10 ['2026-11-23,4.92', '2026-11-25,4.85']
DGS2  ['2026-11-23,4.63', '2026-11-25,4.61']
EFFR  ['2026-11-23,3.88', '2026-11-25,3.88']
```

But **all 12 profiles use the identical `[DGS10, DGS2, EFFR]`** — the generator's intended keyword map
is dead. `tools/gen_profiles.py` has a real purpose-aware table:

```python
{"yield":["DGS10","DGS2"], "inflation":["CPIAUCSL","T10YIE"],
 "fed":["EFFR","DFF"], "m2":["M2SL"], "dollar":["DTWEXBGS"]}
```

which never fires because `d = desc.lower()` is `""`. So bots whose entire premise is a non-yield
series get only yields:

| Profile | Stated purpose | Series shipped | Mismatch |
|---|---|---|---|
| `ai-bubble-watch` | AI **bubble** detection | DGS10, DGS2, EFFR | no credit spread, no equity valuation series |
| `volatility-news-alert-bot` | **Volatility** alerts | DGS10, DGS2, EFFR | no `VIXCLS` — cannot see volatility at all |
| `the-bitcoin-layer` | Bitcoin/macro | DGS10, DGS2, EFFR | no `WALCL`, no liquidity series |
| `regime-cartographer` | Regime mapping | DGS10, DGS2, EFFR | regime needs spread + inflation + credit; has 3 rate levels |
| `bot-69` / `finanzas-ar` / `mercado-br` | Non-US macro (CN/AR/BR) | DGS10, DGS2, EFFR | only US series |

Concrete ids that should be here and are absent: `BAMLH0A0HYM2` (HY OAS — the canonical bubble/credit
series, verified live at 3.77), `T10Y2Y` (curve slope — the generator expects callers to compute 10y−2y
by hand from two series instead, verified live at 0.25), `VIXCLS`, `CPIAUCSL` (verified live 337.476),
`WALCL` (verified live 6,732,044), `DTWEXBGS`.

**[S3]** Note `HY_OAS` is *not* a FRED id — it 404s. The correct id is `BAMLH0A0HYM2`. Worth stating so
a future rule author does not reach for the friendly name.

**[S3]** `DGS10` and `DGS2` are business-day only and emit `.` for holidays; `series()` returns the last
`n` **raw CSV lines** including those, so a "last 5" can contain `.` and downstream maths breaks.

**[S3]** Every macro profile lacks a computed spread. `run()` returns 5 raw strings per series and stops
— no 10y−2y, no inversion flag, no z-score, no change-over-window. The engine does transport, not analysis.

---

## 5. Floors 11_news / 12_ainews — one feed, live, but topically wrong for half the floor

**[S1]** All 53 profiles (39 news + 14 ainews) use the exact same single feed:

```
1 distinct feed urls
53  https://www.federalreserve.gov/feeds/press_all.xml
```

Live and healthy — `HTTP/2 200`, `content-type: text/xml`, 20 items, current (last-modified 2026-11-25).
Parsing works; 8 items per feed are returned. So the floor technically functions and will never error.

The problem is topical. Sample titles a *crypto* bot and an *AI* bot both actually receive:

```
BTC Morning Briefing   -> "Agencies announce dollar thresholds for applicability of truth in lending..."
Crypto News Desk 2.0   -> "Agencies announce dollar thresholds for smaller loan exemption from appraisal..."
Frontier Model Watch   -> "Minutes of the Board's discount rate meetings on October 19 and October 28, 2026"
Specko (AI research)   -> "Federal Reserve announces College Fed Challenge winners"
```

Verified topic counts among the bots: **12 crypto-topic news bots and 14 AI-topic bots** all fed
central-bank consumer-credit notices. `model-news`, `voice-ai-researcher`, `frontier-model-watch`,
`hackobar-ai-news` get zero AI content. `btc-morning-briefing` promises "price, ETF flows, derivatives"
and gets none.

**[S1]** The generator's feed-selection branches are the thing that is dead:

```python
if "crypto" in d or any(w in d for w in CRYPTO_WORDS): feeds=["https://cointelegraph.com/rss"]
if any(w in d for w in (" ai ","ai-","openai","model","llm")): feeds=["https://techcrunch.com/feed/"]
```

Both branches correctly never fire because `d` is `""`. Both target feeds probed:

| URL | Status | Items | Verdict |
|---|---|---|---|
| `federalreserve.gov/feeds/press_all.xml` (used by 53) | 200 | 20 | live, single-topic |
| `cointelegraph.com/rss` (intended for crypto) | 200 | 30 | live, on-topic, **unused** |
| `techcrunch.com/feed/` (intended for AI) | **403** | 0 | **blocked** — would need UA/replacement |
| `federalreserve.gov/feeds/press_monetary.xml` | 200 | 15 | live, narrower Fed |
| `feeds.a.dj.com/rss/RSSMarketsMain.xml` | 200 | 20 | live, markets |

So even after the description bug is fixed, the AI branch points at a 403 and 14 AI bots would go
from "wrong news" to "empty". `/feed/` needs to be swapped for a reachable AI source.

**[S2]** Sentiment lexicon is 12 POS / 14 NEG exact-match tokens with no stemming. Plurals silently
fall through, so ordinary headlines score `neutral`:

```
"Stocks plunge as recession fears grow"  -> neg    (correct)
"Fed holds rates steady"                 -> neutral
"Nvidia beats estimates, shares soar"    -> neutral  <-- should be pos
beat/beats, surge/surges, crash/crashes, plunge/plunges, soar/soars -> only the singular exists
```

A sentiment gate that misses `beats` and `soar` on an earnings headline is close to noise. `plunge` is
also listed twice in `NEG` (it sets, so harmless, but shows the list was hand-typed without checking).

**[S3]** `headlines()` only reads `<item>` then falls back to Atom `<entry>`; RSS 1.0/RDF (`<item>` under
a different namespace) and JSON feeds are unhandled and return `[]` with no error.

---

## 6. Floor 07_stocks — all 78 broken at the CIK level; symbol regex rarely reaches

**[S1] The dominant fact is not the symbol guess, it is `ciks: []`.** All 78 profiles run the `filings`
engine with an empty CIK list, so `filings.run` iterates nothing:

```
78/78 stocks bots return ZERO filings
{'bot': 'warren-buffett', 'filings': {}}
profiles with non-empty ciks: 0 (repo-wide)
```

`warren-buffett`, `pelosi`, `insider`, `edgar`, `13F`-watchers — all structurally empty. The transport is
fine when given an id (`CIK 1067983` returns 10 filings), so this is purely missing config.

**[S2] Country of the symbol bug:** the token regex is `\b([A-Z]{2,5})\b` run against the description,
and descriptions are empty — so in the shipped repo **`source.symbols` does not exist at all on any of the
78** (all use `source.ciks`+`source.forms` only). To measure the regex honestly, I recovered the real
descriptions from the live page and replayed the exact generator expression.

Result over all 78: **54 grab nothing, 15 grab a token that is not a live ticker, 9 grab a real one.**

- **Fake grabs (15) — regex latched onto prose uppercase, verified via Yahoo chart probe:**
  `Edgar`→`SEC`, `Moatmark`→`SEC`, `EvidInvest Research`→`SEC`, `Merger Watch`→`SEC`, `Earnest`→`SEC`,
  `Would Thiel Buy It?`→`SEC`, `Gordon Gekko…`→`SEC`, `观潮`→`US`, `财报锦囊`→`US`,
  `The Great Gatsby`→`US`, `Survivor`→`US`, `InvestBot: Congress trade tracker`→`STOCK`,
  `Invest Bot`→`ETF`, `Money & Stocks by TheWakeninq2`→`ETF`, `Dividend Steward`→`IRA`.
  `SEC`, `US`, `STOCK`, `ETF`, `IRA` are all plausible-looking and all **404** as tickers.
- **Real grabs (9), 8 of them still useless for the stated job (accidental only):** `PM` for a
  "long-only equity research PM" (Philip Morris — coincidence), `AI` for "Gavin Baker" (C3.ai),
  `CAN` for "Warren" (Canaan — not Berkshire), `API` for "토스 증권 주식 투자봇" (Agora — wrong),
  `ETF`/`IBKR`, and genuinely-correct `SPCX`×2 and `MSTR`.
  Only **3 of 78** (`$SPCX Bot`, `SPCX Watch`, `MSTR Morning by Tina`) land a symbol that matches the job.

**[S2]** 10-cell spot-check on the described job, 9 of which are meaningless:
`Watches SEC EDGAR for 10-K/8-K/Form 4` → would fetch `SEC` (should be CIKs); `Fundamentals-first
analyst… from SEC filings` → `SEC`; `Nightly brief on insider filings and 13F` → nothing;
`Type a ticker for a fast read on why it's moving` → nothing (must be user-supplied);
`One-name micro/small-cap book` → nothing; `Alt-data detective… for a ticker` → nothing;
`Robinhood desk: sets limits, watches symbols` → nothing; `Munger playbook` → nothing;
`KPI Data Room: 5-year/20-quarter workbook for one ticker` → nothing.

**[S2]** Malformed document URLs in `filings.recent` — string concat lost the path separator:

```
https://www.sec.govxslF345X06/ownership.xml      (HTTP 000)
https://www.sec.govd197844d8k.htm
```

Should be `https://www.sec.gov/Archives/edgar/data/<cik>/<accession-nodash>/<doc>` (`200` when built
correctly). Every filing link a stocks bot emits today is dead.

**[S3]** All 78 hardcode `forms: [10-K, 10-Q, 8-K, 4]` — identical, so a 13F watcher and an 8-K watcher
are indistinguishable. No `13F-HR`, `SC 13D`, `SC 13G` anywhere despite those being the point of several.

**[S3]** `barrren-wuffet` / `warren` / `warren-buffett` are three profiles with one config; same for
`edgar`/`insider`/`filings` and the `kalshi`/`kalshi-bot`, `poly`/`poly-252` pairs elsewhere. ~1/3 of the
roster is duplicate bodies.

---

## 7. Floors 09_forex (2) and 05_options (19) — neither engine can see FX or options

**[S1]** All 21 profiles are `engine: marketdata`, `source.kind: yahoo`, `symbols: [SPY]` — plus all 73
on `08_crypto` share it. **94/94 request `SPY` and fetch SPY closing prices:**

```
09_forex/xauusd.yaml        -> {'SPY': [718.78, 716.70, 728.32]}
05_options/options-101.yaml -> {'SPY': [718.78, 716.70, 728.32]}
```

Both floors are, at runtime, an S&P ETF quote feed. `xauusd` ("XAUUSD 交易总管") delivers no
gold, no dollar, no FX. `crypto-options-bot` delivers no crypto and no option.

**[S1]** `marketdata.run` has **no branch at all** for forex or options. Source inspection:

```
run() mentions 'forex': False   'fx': False
run() mentions 'option': False  'strike': False  'expiry': False  'chain': False
```

There is no strike, expiry, implied vol, greeks, open interest or bid/ask anywhere in the repo. A
"wheel" bot cannot know an option exists. `kind` supports only `yahoo`, `metal`, `coingecko`,
`hyperliquid`, `jup` — `metal` would have been the honest choice for `xauusd` but is unused.

**[S2]** Yahoo *can* serve both — so this is a config miss, not a hard provider limit, but with caveats:

| Symbol probed | Result | Note |
|---|---|---|
| `EURUSD=X`, `GBPUSD=X`, `USDJPY=X` | 200 | FX pairs work |
| `GC=F` | 200 | gold futures works |
| `XAUUSD=X` | **404** | spot XAUUSD is *not* on Yahoo — must map to `GC=F` or `XAU` |
| `^VIX` | 200 | volatility works |
| `SPY261218C00700000` | 200 | a *specific* contract works |
| `SPY260116C00700000` / `SPY241220C00500000` | 404 | expired/wrong-strike contracts 404 — contracts must be computed from today, not hardcoded |

So even a well-intentioned hardcoded option symbol rots. Only a chain lookup (which does not exist here)
is durable. `XAUUSD=X` → 404 is a specific trap for whoever fixes `xauusd`.

**[S3]** `marketdata.run` does no OHLC and no change calculation — it returns `[-3:]` closes. No %change,
no range, nothing a forex/options desk actually quotes.

---

## 8. Cross-cutting: the floors that are quietly smaller than advertised

**[S1]** `315/315 schedule: ''` → `tower.py cron-gen` prints only its own header comment:

```
# bot-tower generated crontab — paste into crontab -e
```

No bot is scheduled. Combined with `mode: research` on ~80% of profiles, the tower has no autonomous pulse.

**[S2]** `01_desks` — 20/20 share one source `{topic: daily desk brief, facts: {}}`. Every desk returns 4
seat strings that are literally `'[template] <seat> sees no decisive edge; bias NEUTRAL; risk = regime
change.'` and `tally: SPLIT`, `llm: False`. Different desks are indistinguishable; all 4 seats agree
because they read the same empty `facts`.

**[S2]** `03_risk` — 20/20 share one spec, and `riskgate.run` reads `p["spec"]` while it is under
`source.spec`, so as shipped it evaluates an empty dict and returns the same VETO for all 20:

```
distinct risk verdicts across 20 bots: {'VETO'}
as shipped: strategy '?', score 25, ['no stop loss defined', ...]
hoisted   : strategy 'pending-config', score 35, ['negative expectancy 0.00% - fee drag 0.00%', ...]
```

A floor whose entire output is one constant verdict cannot rank anything. **`riskgate` still has no
`or`-fallback** as of writing — unlike backtest/detector it will keep reading `{}`.

**[S3]** `tests/` has 6 passing tests and none of them execute an engine against a profile. All floor
breakages above pass CI.

---

## Ranking by real analytical usefulness

Ranks are *current shipped state*, not potential. All 12 are close to the floor; ordering reflects how
much genuine, non-duplicated data reaches the output.

| # | Floor | Why |
|---|---|---|
| 1 | **10_macro** | Only floor returning real, fresh external numbers from a correct authoritative source. Series are valid and live. Loses points for being identical across all 12 and for including no computed spread — but every run yields actual yields. |
| 2 | **11_news** | Transport and parsing genuinely work, feed is live with 20 current items, sentiment attached. Demoted hard because 12 crypto and 14 AI bots are fed one central-bank feed and the lexicon misses plurals — but it is the only floor producing timestamped external text. |
| 3 | **02_backtesting** | The one floor where an engine does a real computation: fees, slippage, drawdown, equity curve. Currently one hardcoded strategy so all 7 are identical, and the baseline is not like-for-like — but the maths underneath is legitimate and would differentiate the moment params vary. |
| 4 | **12_ainews** | Same machinery as 11_news and slightly worse topically (14/14 bots want AI, all get Fed). Ranked below 11 only because the AI branch's intended feed is a 403, so its fix path is blocked without a feed swap. |
| 5 | **04_prediction** | Unique data domain (event probabilities) nothing else covers, live API. Undercut by `search: ''` making all 14 identical, client-side-only search, and a calibration ledger with no resolver. |
| 6 | **03_risk** | Real deterministic logic — expectancy, fee drag, leverage cap, stop width — able to produce ALLOW/VETO with reasons. Demoted because it reads a key the profiles do not provide, so it currently emits one constant VETO for 20 bots. |
| 7 | **08_crypto** | 73 bots, all on SPY. Crypto transport exists (`hyperliquid`, `coingecko`, `jup`) and works, and crypto is the one asset class with reliable free data here — so the fix is cheap — but zero bots currently request a crypto asset. |
| 8 | **06_technicals** | Engine is real for 3 of 5 rule types and fires correctly when configured. Ranked below crypto because the config miss is total (`17/17` empty) *and* 4 headline indicators have no implementation at all, so more work is needed than a data swap. |
| 9 | **05_options** | 19 bots with no option data: no chain, no strike, no expiry, no greeks, no OI. Only the underlying SPY close. Option contracts do resolve on Yahoo but rot when hardcoded. |
| 10 | **09_forex** | 2 bots, no FX data, and the flagship `xauusd` symbol (`XAUUSD=X`) 404s on Yahoo so it needs an explicit remap. Above 05 only on principle (2 bots, narrower surface). |
| 11 | **07_stocks** | 78 bots — the largest floor — and the emptiest: `ciks: []` on all 78 means `{}` every run, PLUS dead document URLs, PLUS a regex that lands a non-ticker in 15/78 and nothing in 54/78. Zero usable output today. |
| 12 | **01_desks** | Lowest information density: 4 canned `[template]` strings per bot, `llm: False`, `tally: SPLIT` always, identical across 20 bots. A desk brief that says "no decisive edge" four times carries almost no signal. |

---

## Fix order (highest analytical return first)

1. **`tools/gen_profiles.py`**: `gb-desc` → `gb-about`. One token; restores all 315 descriptions and
   re-enables every dead heuristic below. Re-run, diff, expect large churn.
2. **Key mismatch**: make engines accept `source.<key>` — `riskgate` (`spec`) is still unfixed.
3. **Hoist config that needs human judgement** — the generator defaults are placeholders, not configs:
   `ciks` (any real 13F/FOMC CIK), real `rules`, per-bot `strategy` params, `search` terms.
4. **`marketdata`**: add `forex` and `options` kinds; map `xauusd` → `GC=F`; compute option contracts
   from today rather than hardcoding.
5. **`macro`**: add computed `T10Y2Y`-style spreads, `BAMLH0A0HYM2`, `VIXCLS`; let per-bot series differ.
6. **`filings`**: fix `www.sec.gov` + `/Archives/...` URL concat.
7. **`news`**: swap `techcrunch.com/feed/` (403) for a reachable AI feed; wire `cointelegraph.com/rss`;
   stem or expand the sentiment lexicon.
8. **`predict`**: send search server-side, or fetch >`limit` before filtering; add a resolver for `resolved`.
9. **`detector`**: implement Bollinger/MACD/stochastic/VWAP, or rename the bots that claim them.
10. **Populate `schedule`** on the profiles that should actually run.

---

## Method / repro

Everything here was executed, not eyeballed: `yaml.safe_load` over every profile, direct `run()` calls
per engine, Yahoo chart probes per candidate symbol, `curl -sI` per feed, FRED CSV per series id.
Real descriptions for §6 were recovered by re-parsing the live page with the *correct* `gb-about`
selector and replaying the generator's own `\b([A-Z]{2,5})\b` expression — 78/78 matched, confirming the
harness reproduces shipped behaviour. Concurrency caveat repeated: `backtest`/`detector`/`marketdata`/
`tower.py` changed under me mid-audit; `backtest`+`detector` key-fallbacks landed and are reflected above,
`riskgate` had not.
