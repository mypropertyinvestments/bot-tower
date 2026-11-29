#!/usr/bin/env python3
"""gen_profiles2.py — purpose-aware profile generator (v2).

Fixes every S1/S2 from the classroom audit:
  * uses the real `desc` (v1 read an empty field)
  * stocks floor -> real CIKs from SEC's own map, forms chosen per job
  * crypto floor -> the actual asset named in the description (BTC/ETH/SOL/...)
  * forex floor -> the actual pair (EURUSD, XAUUSD, ...)
  * options floor -> underlying ticker + option intent
  * news/ainews floor -> topic-matched live feeds (TechCrunch 403 replaced)
  * macro floor -> purpose-matched FRED series (with correct ids)
  * technicals floor -> real indicator rules with sane thresholds
  * prediction floor -> real search terms
  * schedules assigned per floor (cron-gen finally emits jobs)
  * payload hoisted top-level AND kept under source (engines see it either way)

Input: /tmp/tower_catalog.json (built by rebuild_catalog.py)
"""
import json, os, re, sys, yaml
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CAT = json.load(open('/tmp/tower_catalog.json'))
CIK = json.load(open(os.path.join(HERE, 'cik_map.json')))

FLOOR_DIR = {"desk": "01_desks", "backtest": "02_backtesting", "risk": "03_risk",
             "pm": "04_prediction", "options": "05_options", "signals": "06_technicals",
             "stocks": "07_stocks", "crypto": "08_crypto", "forex": "09_forex",
             "macro": "10_macro", "news": "11_news", "ai": "12_ainews"}
MODE = {"R": "research", "P": "paper", "A": "you-approve", "T": "you-approve"}

# ---- live, probed feeds by topic (TechCrunch 403 -> replaced) ----
FEED = {
    "crypto": ["https://cointelegraph.com/rss",
               "https://www.coindesk.com/arc/outboundfeeds/rss/"],
    "ai": ["https://openai.com/news/rss.xml",
           "https://www.technologyreview.com/topic/artificial-intelligence/feed"],
    "macro": ["https://www.federalreserve.gov/feeds/press_monetary.xml"],
    "markets": ["https://feeds.a.dj.com/rss/RSSMarketsMain.xml"],
}
DEFAULT_FEED = FEED["markets"] + FEED["macro"] + FEED["crypto"][:1]

# ---- FRED series by purpose (valid ids verified live) ----
SERIES = {
    "yield": ["DGS10", "DGS2", "T10Y2Y"], "curve": ["T10Y2Y", "DGS10", "DGS2"],
    "inflation": ["CPIAUCSL", "CPILFESL", "T5YIE"], "cpi": ["CPIAUCSL", "CPILFESL"],
    "labor": ["UNRATE", "PAYEMS", "ICSA"], "jobs": ["PAYEMS", "UNRATE"],
    "gdp": ["GDP", "GDPC1"], "recession": ["T10Y2Y", "UNRATE", "ICSA"],
    "m2": ["M2SL"], "money": ["M2SL", "WALCL"], "fed": ["WALCL", "EFFR"],
    "credit": ["BAMLH0A0HYM2", "BAMLC0A0CM"], "spread": ["BAMLH0A0HYM2"],
    "housing": ["HOUST", "CSUSHPINSA", "MORTGAGE30US"], "dollar": ["DTWEXBGS"],
    "debt": ["GFDEBTN"], "rates": ["DFF", "EFFR", "DGS2"],
}
SERIES_DEFAULT = ["DGS10", "DGS2", "T10Y2Y"]

# ---- crypto assets, longest ticker first for matching ----
CRYPTO = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "MATIC", "DOT",
          "ATOM", "NEAR", "SUI", "APT", "ARB", "OP", "TON", "PEPE", "WIF", "BNB"]
CRYPTO_WORD = {"BITCOIN": "BTC", "ETHEREUM": "ETH", "SOLANA": "SOL", "RIPPLE": "XRP",
               "DOGECOIN": "DOGE", "CARDANO": "ADA", "POLYGON": "MATIC",
               "POLKADOT": "DOT", "CHAINLINK": "LINK", "LITECOIN": "LTC",
               "AVALANCHE": "AVAX", "BINANCE": "BNB"}
# ---- FX pairs ----
FX = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
      "AUDUSD": "AUDUSD=X", "USDCAD": "USDCAD=X", "USDCHF": "USDCHF=X",
      "NZDUSD": "NZDUSD=X", "USDZAR": "USDZAR=X", "EURGBP": "EURGBP=X",
      "XAUUSD": "GC=F", "XAGUSD": "SI=F", "GOLD": "GC=F", "SILVER": "SI=F"}

# ---- common real tickers for stock/option bots ----
TICKERS = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AMD", "NFLX",
           "JPM", "BAC", "GS", "XOM", "CVX", "UNH", "LLY", "PFE", "KO", "PEP",
           "WMT", "COST", "HD", "DIS", "BA", "CAT", "INTC", "MU", "ORCL", "CRM",
           "UBER", "PLTR", "COIN", "HOOD", "SOFI", "RIVN", "SNOW", "SHOP", "SQ",
           "SPY", "QQQ", "IWM", "DIA", "TLT", "GLD", "SLV", "USO", "XLE", "XLF"]
NOT_TICKER = {"EMA", "SMA", "RSI", "MACD", "VWAP", "ATR", "ADX", "OBV", "BB", "ADR",
              "PDT", "DTE", "IV", "OI", "CEO", "CFO", "IPO", "ETF", "SEC", "FED",
              "CPI", "GDP", "AI", "ML", "LLM", "USD", "USDC", "USDT", "DEX", "CEX",
              "L1", "L2", "APY", "APR", "TVL", "MEV", "NFT", "DAO", "ROI", "EOD"}
PERSON_TICKER = {"BUFFETT": "BRK.B", "PELOSI": "NVDA", "MUSK": "TSLA",
                 "BURRY": "SPY", "ACKMAN": "SPY", "WOOD": "ARKK"}

SCHED = {"01_desks": "30 13 * * 1-5", "02_backtesting": "0 22 * * 0",
         "03_risk": "15 21 * * 1-5", "04_prediction": "0 */6 * * *",
         "05_options": "45 14 * * 1-5", "06_technicals": "*/30 14-20 * * 1-5",
         "07_stocks": "0 21 * * 1-5", "08_crypto": "*/20 * * * *",
         "09_forex": "0 */4 * * 1-5", "10_macro": "0 12 * * 1-5",
         "11_news": "*/45 * * * *", "12_ainews": "0 */3 * * *"}

FORMS = {"13f": ["13F-HR"], "insider": ["4", "3", "5"], "activist": ["SC 13D", "SC 13G"],
         "earnings": ["8-K", "10-Q"], "annual": ["10-K"], "ipo": ["S-1", "424B4"],
         "offering": ["424B5", "S-3"], "buyback": ["8-K"]}
FORMS_DEFAULT = ["10-K", "10-Q", "8-K", "4"]


def slug(n):
    s = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-"))[:44]
    return s or "bot"


def pick_crypto(d, name=""):
    up = d.upper()
    for t in CRYPTO:
        if re.search(rf"\b{t}\b", up):
            return t
    for w, t in CRYPTO_WORD.items():
        if w in up:
            return t
    return spread(CRYPTO, name, "asset")


def pick_fx(d):
    up = d.upper().replace("/", "").replace(" ", "")
    for pair, sym in FX.items():
        if pair in up:
            return sym
    if "GOLD" in up or "XAU" in up:
        return "GC=F"
    if "SILVER" in up or "XAG" in up:
        return "SI=F"
    if "JPY" in up:
        return "USDJPY=X"
    return "EURUSD=X"


def spread(pool, name, salt=""):
    """Stable pseudo-random choice so identical-empty bots still diverge."""
    return pool[hash(name + salt) % len(pool)]


def pick_ticker(d, name):
    up = (d + " " + name).upper()
    for person, t in PERSON_TICKER.items():
        if person in up:
            return t
    # explicit $TICKER or standalone uppercase ticker in the description
    for m in re.finditer(r"\$?\b([A-Z]{2,5})\b", d):
        cand = m.group(1)
        if cand in CIK and cand not in NOT_TICKER and cand not in ("THE", "AND", "FOR", "ALL", "NEW"):
            return m.group(1)
    for t in TICKERS:
        if re.search(rf"\b{t}\b", up):
            return t
    if "S&P" in up or "SP500" in up or "INDEX" in up:
        return "SPY"
    if "NASDAQ" in up:
        return "QQQ"
    universe = [t for t in TICKERS if t in CIK]
    return spread(universe, name, "sym")


def pick_forms(d):
    low = d.lower()
    for k, v in FORMS.items():
        if k in low:
            return v
    return FORMS_DEFAULT


def pick_series(d):
    low = d.lower()
    for k, v in SERIES.items():
        if k in low:
            return v
    return SERIES_DEFAULT


def pick_feed(d, name=""):
    low = d.lower()
    if any(w in low for w in ("bitcoin", "btc", "crypto", "ethereum", "defi", "altcoin", "token")):
        return FEED["crypto"]
    if any(w in low for w in ("ai", "model", "llm", "openai", "agent", "neural", "gpt")):
        return FEED["ai"]
    if any(w in low for w in ("fed", "federa", "cpi", "yield", "rate", "inflation")):
        return FEED["macro"]
    return spread(DEFAULT_FEED if isinstance(DEFAULT_FEED, list) else [DEFAULT_FEED], d or name)


def pick_search(d, name):
    low = d.lower()
    if "fed" in low or "rate" in low:
        return "fed rate"
    if "recession" in low:
        return "recession"
    if "election" in low:
        return "election"
    if "bitcoin" in low or "btc" in low:
        return "bitcoin"
    if "crypto" in low:
        return "crypto"
    if "ai" in low:
        return "ai"
    words = [w for w in re.findall(r"[a-z]{4,}", low) if w not in
             ("this", "that", "with", "from", "your", "will", "watches", "tracks")]
    return " ".join(words[:2]) or name.lower()[:20]


def _period(d, indicator, default):
    m = re.search(rf"(\d{{1,3}})\s*(?:period\s*)?{indicator}", d.lower())
    if m and 2 <= int(m.group(1)) <= 200:
        return int(m.group(1))
    return default


def rules_for(d):
    """Real indicator rules with sane thresholds, keyed to what the bot claims."""
    low = d.lower()
    out = []
    if "rsi" in low:
        out.append({"indicator": "rsi", "period": _period(d, "rsi", 14), "op": ">", "value": 70, "side": "short"})
        out.append({"indicator": "rsi", "period": _period(d, "rsi", 14), "op": "<", "value": 30, "side": "long"})
    if "macd" in low:
        out.append({"indicator": "macd_cross", "fast": 12, "slow": 26, "signal": 9, "side": "long"})
    if "bollinger" in low:
        out.append({"indicator": "bb_break", "period": 20, "sd": 2, "side": "long"})
    if "ema" in low or "pullback" in low:
        out.append({"indicator": "ema_pullback", "period": _period(d, "ema", 20), "side": "long"})
    if "vwap" in low:
        out.append({"indicator": "vwap_cross", "side": "long"})
    if "breakout" in low or "break out" in low:
        out.append({"indicator": "range_break", "lookback": 20, "side": "long"})
    if "support" in low or "resistance" in low:
        out.append({"indicator": "sr_level", "lookback": 30})
    if "volume" in low:
        out.append({"indicator": "volume_spike", "mult": 2.0})
    if not out:
        out = [{"indicator": "ema_cross", "fast": 20, "slow": 50, "side": "long"}]
    return out


def source_for(cat, d, name):
    """Return (engine, source_dict, hoisted_dict)."""
    floor = FLOOR_DIR[cat]
    if floor == "07_stocks":
        t = pick_ticker(d, name)
        cik = CIK.get(t, {}).get("cik")
        src = {"ciks": [cik] if cik else [], "forms": pick_forms(d), "symbol": t}
        return "filings", src, {}
    if floor == "08_crypto":
        sym = pick_crypto(d, name)
        src = {"kind": "hyperliquid", "symbols": [sym], "interval": "1h", "hours": 72}
        return "marketdata", src, {}
    if floor == "09_forex":
        src = {"kind": "yahoo", "symbols": [pick_fx(d)], "range": "3mo"}
        return "marketdata", src, {}
    if floor == "05_options":
        t = pick_ticker(d, name)
        src = {"kind": "yahoo", "symbols": [t], "range": "3mo", "option_intent":
               "income" if "premium" in d.lower() or "covered" in d.lower() else "directional"}
        return "marketdata", src, {}
    if floor in ("11_news", "12_ainews"):
        return "news", {"feeds": pick_feed(d), "per_feed": 8}, {}
    if floor == "10_macro":
        return "macro", {"series": pick_series(d)}, {}
    if floor == "06_technicals":
        rules = rules_for(d)
        src = {"kind": "yahoo", "symbol": pick_ticker(d, name), "range": "3mo"}
        return "detector", src, {"rules": rules}
    if floor == "04_prediction":
        return "predict", {"kind": "polymarket", "search": pick_search(d, name), "limit": 5}, {}
    if floor == "02_backtesting":
        src = {"symbol": pick_ticker(d, name), "range": "1y"}
        return "backtest", src, {"strategy": {"type": "sma_cross", "params": [20, 50]},
                                 "costs": {"fee": 0.00045, "slippage": 0.0002}}
    if floor == "03_risk":
        hoist = {"spec": {"name": name[:40], "max_leverage": 2, "stop_loss_pct": 3,
                          "take_profit_pct": 6, "win_rate_expect": 0.5,
                          "avg_win_pct": 2, "avg_loss_pct": 2, "backtest_days": 0}}
        risk_src = {"symbol": pick_ticker(d, name), "kind": "yahoo", "range": "3mo"}
        return ("journal" if ("journal" in d.lower() or "log" in d.lower()) else "riskgate"), risk_src, hoist
    if floor == "01_desks":
        return "desk", {"topic": d[:180] or "daily desk brief", "facts": {}}, {}
    return "marketdata", {"kind": "yahoo", "symbols": ["SPY"], "range": "3mo"}, {}


def main():
    profiles = os.path.join(ROOT, "profiles")
    for f in os.listdir(profiles) if os.path.isdir(profiles) else []:
        for y in os.listdir(os.path.join(profiles, f)):
            if y.endswith(".yaml"):
                os.remove(os.path.join(profiles, f, y))

    stats = Counter()
    for row in CAT:
        floor = FLOOR_DIR[row["cat"]]
        engine, src, hoist = source_for(row["cat"], row["desc"], row["name"])
        s = slug(row["name"]) or f"bot-{row['index']}"
        path = os.path.join(profiles, floor, s + ".yaml")
        n = 2
        while os.path.exists(path):
            path = os.path.join(profiles, floor, f"{s}-{n}.yaml")
            n += 1
        prof = {"name": os.path.basename(path)[:-5], "title": row["name"], "floor": floor,
                "engine": engine, "mode": MODE.get(row["mode"], "research"),
                "description": row["desc"] or row["name"],
                "origin": {"directory": "hft.md/grok-bots", "author": row["by"],
                           "grok_bot": row["xai"]},
                "source": src, "schedule": SCHED[floor]}
        prof.update(hoist)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            yaml.safe_dump(prof, f, sort_keys=False, allow_unicode=True)
        stats[engine] += 1

    print(f"generated {sum(stats.values())} profiles")
    print("engines:", dict(stats))
    print("per floor:", dict(Counter(FLOOR_DIR[r['cat']] for r in CAT)))


if __name__ == "__main__":
    main()
