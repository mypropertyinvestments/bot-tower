# Bot Tower 🏰

**315 trading bots, 12 floors, one server.** A self-hosted rebuild of the hft.md
"Grok Bot Tower" — every bot rebuilt as a YAML profile on 12 shared engines that
run on *your* machine with *your* keys. No third-party cloud, no black-box prompts,
no key exposure.

```
Floor 01  Full trading desks   (20 bots)   multi-agent paper desks
Floor 02  Backtesting          (7 bots)    strategy validation with cost models
Floor 03  Risk & journals      (20 bots)   pre-trade risk gates, trade journals
Floor 04  Prediction markets   (14 bots)   Kalshi/Polymarket trackers & scorecards
Floor 05  Options              (19 bots)   chains, IV, greeks, desk ideas
Floor 06  Technical setups     (17 bots)   candlestick/indicator detectors
Floor 07  Stocks               (78 bots)   screeners, EDGAR, earnings, flows
Floor 08  Crypto               (73 bots)   on-chain, perps, funding, liquidations
Floor 09  Forex & gold         (2 bots)    XAU/XAG/FX levels
Floor 10  Macro                (12 bots)   Fed, yields, CPI, liquidity
Floor 11  News & sentiment     (39 bots)   RSS/X scrapers, sentiment gates
Floor 12  AI news & models     (14 bots)   model releases, AI-capex trackers
```

## The idea

The original tower is 315 Grok bots. But look closer: they sit on **12 floors**
because there are really only **12 kinds of machine**. A "bot" = one engine +
one config (persona, data sources, schedule, risk rails). So this repo ships the
12 engines once and generates all 315 bots as configs. Your LLM (any OpenAI-compatible
endpoint — Grok, GLM, local Ollama) is only invoked where thinking is actually
needed; everything else is deterministic code on cron.

## Safety model (non-negotiable)

| Mode | Meaning | Enforcement |
|---|---|---|
| `research` | reads data, writes reports. **No orders, ever.** | engine refuses order calls |
| `paper` | trades the broker's **paper** API only | paper endpoint hardcoded |
| `you-approve` | drafts a trade → your feed → you execute/approve | nothing sends without your tap |
| `auto` | ⛔ **disabled at core level** | `ALLOW_AUTONOMOUS_REAL_TRADING` does not exist |

Live-money endpoints are deliberately **absent from the codebase**. Paper keys stay
on your server. The core refuses to boot in `auto` mode.

## Quick start

```bash
git clone https://github.com/YOURUSER/bot-tower.git
cd bot-tower
cp .env.example .env          # add your paper keys
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # stdlib-only core; optional extras listed

# smoke test
python3 tower.py doctor

# run a bot
python3 tower.py run profiles/07_stocks/ai-trading-bot.yaml

# list all 315
python3 tower.py list | head -30
```

## Layout

```
tower.py              # CLI: doctor / list / run / cron-gen
core/                 # 12 engines (see core/README.md)
profiles/             # 315 bot configs in 12 floor dirs (01_desks .. 12_ainews)
schedules/            # generated crontab blocks (python3 tower.py cron-gen)
docs/                 # per-floor guides + rebuild notes
tests/                # safety invariants (python3 -m pytest tests/ -q)
```

## The 12 engines

| Engine | Feeds | Output |
|---|---|---|
| `alpaca` | paper REST | orders, positions, account |
| `marketdata` | Yahoo/gold-api/CoinGecko/Hyperliquid/jup.ag | quotes, bars, funding |
| `macro` | FRED CSV | yields, M2, spreads |
| `filings` | SEC EDGAR | 10-K/10-Q/8-K/13F/Form4 |
| `news` | RSS/Atom + web | headlines, sentiment gate |
| `onchain` | Solana/EVM RPC | wallets, tokens, whales |
| `backtest` | bars + cost model | equity, drawdown, WR |
| `detector` | bars | pattern signals (fire-once) |
| `journal` | local sqlite/md | trade logs, scorecards |
| `riskgate` | any strategy spec | veto/allow report |
| `desk` | LLM + tools | multi-seat debate → verdict |
| `predict` | prediction APIs | markets, calibration scores |

## Provenance

Bot catalog, names, descriptions and floor taxonomy: [hft.md/grok-bots](https://hft.md/grok-bots/)
(directory by hft.md; bots originally by their listed X authors). This repo is an
independent self-hosted implementation — no affiliation with x.ai, Grok, or the bot
authors. Each profile credits its origin author in `origin.author`.

## License

MIT for the code. Bot descriptions/ideas credit their original authors via the
hft.md directory.
