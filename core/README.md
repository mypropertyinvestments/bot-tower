# 12 Engines — design notes

Every bot in `profiles/` runs on exactly one engine. Engines are importlib modules
in `core/` exposing `check()` (doctor) and `run(profile)`.

| engine | file | external deps | notes |
|---|---|---|---|
| alpaca | alpaca.py | none (urllib) | PAPER endpoint only, hardcoded |
| marketdata | marketdata.py | none | Yahoo UA header; gold-api; CoinGecko; Hyperliquid client passthrough |
| macro | macro.py | none | FRED CSV series |
| filings | filings.py | none | SEC EDGAR full-text + submissions JSON |
| news | news.py | none | RSS/Atom via urllib; sentiment = lexicon gate (no LLM needed) |
| onchain | onchain.py | none | Solana JSON-RPC + EVM multichain passthrough |
| backtest | backtest.py | none | bars → equity/drawdown/WR with fee+slippage model |
| detector | detector.py | none | indicator/pattern math, fire-once state dir |
| journal | journal.py | none | markdown + jsonl trade log, win-rate scorecard |
| riskgate | riskgate.py | none | static + statistical veto checks on a strategy spec |
| desk | desk.py | any OpenAI-compatible LLM endpoint (optional) | multi-seat debate; degrades to templated verdicts without LLM |
| predict | predict.py | none | prediction-market APIs (Kalshi/Polymarket public endpoints), calibration ledger |

## Hard safety rails (in code, not docs)

1. `alpaca.py` contains ONLY `https://paper-api.alpaca.markets`. There is no live
   endpoint string anywhere in the repo. `grep -r "alpaca.markets" core/ | grep -v paper`
   must return nothing — this is checked in `tests/test_safety.py`.
2. `run()` in every engine receives the profile's `mode`:
   - `research`: order-raising calls raise `SafetyError`
   - `paper`: allowed on paper API
   - `you-approve`: orders are rendered as drafts to `outbox/` and never sent
3. Fire-once semantics live in `state.py` (`seen/mark`) — alerts never repeat.
4. All engines are stdlib-only except `desk.py` (optional LLM via plain HTTP).
