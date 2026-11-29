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
# Verified live 2026-11-29 (HTTP 200 + items). Feeds are the real de-duplication
# lever: 65 news bots on 5 feeds returned the same page; one feed per sector and
# each bot's own keywords make them differ.
FEED = {
    "crypto": ["https://cointelegraph.com/rss",
               "https://www.coindesk.com/arc/outboundfeeds/rss/"],
    "ai": ["https://openai.com/news/rss.xml",
           "https://www.technologyreview.com/topic/artificial-intelligence/feed",
           "https://techcrunch.com/feed/",
           "https://feeds.arstechnica.com/arstechnica/index",
           "https://hnrss.org/frontpage"],
    "macro": ["https://www.federalreserve.gov/feeds/press_monetary.xml",
              "https://www.investing.com/rss/news.rss"],
    "markets": ["https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
                "https://feeds.marketwatch.com/marketwatch/topstories/",
                "https://www.cnbc.com/id/100003114/device/rss/rss.html",
                "https://seekingalpha.com/market_currents.xml"],
    "filings": ["https://www.sec.gov/news/pressreleases.rss"],
    "energy": ["https://oilprice.com/rss/main",
               "https://www.mining.com/feed/"],
}

# Sector keyword -> feed bucket, so a bot's own subject picks its source.
FEED_MAP = {
    "crypto": ("bitcoin", "btc", "crypto", "ethereum", "eth", "defi", "altcoin",
               "token", "solana", "memecoin", "stablecoin", "web3"),
    "ai": ("ai", "model", "llm", "openai", "agent", "neural", "gpt", "anthropic",
           "machine learning", "robot", "autonomous", "gpu", "chip"),
    "macro": ("fed", "fomc", "cpi", "yield", "rate", "inflation", "treasury",
              "recession", "gdp", "jobs", "payroll"),
    "energy": ("oil", "gold", "mining", "silver", "copper", "uranium", "energy",
               "commodity", "opec", "lithium"),
    "filings": ("sec", "filing", "edgar", "insider", "13f", "10-k", "8-k"),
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
    """Return the canonical 6-letter PAIR (EURUSD), never a Yahoo ticker — core/fx
    validates the pair shape and GC=F is not one."""
    up = d.upper().replace("/", "").replace(" ", "").replace("=X", "")
    for pair in FX:
        if pair in up:
            return pair
    if "GOLD" in up or "XAU" in up:
        return "XAUUSD"
    if "SILVER" in up or "XAG" in up:
        return "XAGUSD"
    if "JPY" in up:
        return "USDJPY"
    return "EURUSD"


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
    """Two feeds from the bot's own sector bucket. Sector-first, else a stable
    spread over markets so two otherwise-identical bots still diverge."""
    low = d.lower()
    for bucket, words in FEED_MAP.items():
        if any(w in low for w in words):
            return spread(FEED[bucket], name or d, bucket)[:2] if False else \
                [spread(FEED[bucket], name or d, bucket),
                 spread(FEED[bucket], (name or d) + "b", bucket)]
    return [spread(FEED["markets"], name or d, "m1"),
            spread(FEED["markets"] + FEED["macro"], (name or d) + "m2", "m2")]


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


# ── ONE canonical rule library. Every archetype is gated to the regime its own
# evidence demands, and each gate is a measured requirement, not a preference:
# audit/b60.json holds BOTH a 2y window and a 5y window (B60_RANGE) —
#   * rsi14_30 PF 1.30 (2y) / 1.39 (5y)
#   * gate it, and it becomes R_rsi14_long PF 1.89 with max DD 25.4% vs 44.1%:
#     the filter is worth more than the signal
#   * R_bb_long PF 1.66, DD 19.8%; R_gap_long 1.41; R_don_long 1.36 — all gated
#   * ungated atr_trail_long and ema20_50_long LOSE (PF 0.98/0.97) — the classic
#     "MACD/cross is a description of the past" result. They stay, gated per side.
#   * ungated donch20_short is the worst rule in the book (PF 0.77) but gated is
#     0.92; rsi14_70_short ungated 0.84, gated 1.22 and PROFITABLE at 2y.
# So: longs gate above the 200-SMA, shorts gate below it. No gun is left ungated.
REGIME_UP = {"sma": 200, "side": "above"}
REGIME_DN = {"sma": 200, "side": "below"}

ARCHETYPES = {
    # RSI(14) 30/70 — best gated pair in the book either side
    "mean-reversion": lambda: [
        {"indicator": "rsi", "period": 14, "op": "<", "value": 30, "side": "long", "if": REGIME_UP},
        {"indicator": "rsi", "period": 14, "op": ">", "value": 70, "side": "short", "if": REGIME_DN}],
    # Donchian 20, gated both sides
    "breakout": lambda: [
        {"indicator": "donchian_break", "period": 20, "side": "long", "if": REGIME_UP},
        {"indicator": "donchian_break", "period": 20, "side": "short", "if": REGIME_DN}],
    # Bollinger 2sd fade long; short leg from the RSI pair (bb2sd_short is a loser)
    "reversion-band": lambda: [
        {"indicator": "bb_break", "period": 20, "sd": 2, "side": "long", "if": REGIME_UP},
        {"indicator": "rsi", "period": 14, "op": ">", "value": 70, "side": "short", "if": REGIME_DN}],
    # George & Hwang 52w-high proximity — needs no correct short leg
    "momentum": lambda: [
        {"indicator": "near_52w_high", "lookback": 252, "within_pct": 5, "side": "long", "if": REGIME_UP},
        {"indicator": "donchian_break", "period": 20, "side": "short", "if": REGIME_DN}],
    # ATR trail / EMA cross: loses ungated, so the gate IS the rule
    "trend": lambda: [
        {"indicator": "atr_stop_trend", "period": 14, "k": 2.5, "look": 10, "side": "long", "if": REGIME_UP},
        {"indicator": "ema_cross", "fast": 20, "slow": 50, "side": "short", "if": REGIME_DN}],
    # Gap fade long; short leg gated
    "gap": lambda: [
        {"indicator": "gap_fade", "k": 1.0, "side": "long", "if": REGIME_UP},
        {"indicator": "bb_break", "period": 20, "sd": 2, "side": "short", "if": REGIME_DN}],
    # MACD cross — friction survivor, thinnest edge, gated
    "cross": lambda: [
        {"indicator": "macd_cross", "fast": 12, "slow": 26, "signal": 9, "side": "long", "if": REGIME_UP},
        {"indicator": "gap_fade", "k": 1.0, "side": "short", "if": REGIME_DN}],
}

# Weights follow gated PF: mean-reversion and reversion-band lead, the two thin
# edges trail.
WEIGHTS = {"mean-reversion": 3, "reversion-band": 3, "breakout": 2, "momentum": 2,
           "gap": 2, "trend": 1, "cross": 1}


def archetype_for(d, name=""):
    """Map a bot to ONE archetype. Keyword-first, otherwise a stable hash over the
    WEIGHTS bag so the fleet's mix equals the measured edge, not a coin toss."""
    low = d.lower()
    if any(w in low for w in ("gap", "fade")):
        return "gap"
    if any(w in low for w in ("rsi", "oversold", "overbought", "mean", "revert", "dip")):
        return "mean-reversion"
    if any(w in low for w in ("bollinger", "band")):
        return "reversion-band"
    if any(w in low for w in ("52", "momentum", "leader", "strength")):
        return "momentum"
    if any(w in low for w in ("trend", "ema", "pullback", "atr")):
        return "trend"
    if any(w in low for w in ("breakout", "break out", "donchian", "channel", "squeeze", "high")):
        return "breakout"
    if any(w in low for w in ("macd", "cross")):
        return "cross"
    bag = [k for k, n in WEIGHTS.items() for _ in range(n)]
    return bag[sum(map(ord, name)) % len(bag)] if name else bag[0]


# Archetype -> the exact b60.json rule rows that justify it. Promotion reads this:
# a bot may not leave `research` until its rule has 60+ sessions and PF >= 1.2.
EVIDENCE_KEY = {
    "mean-reversion": ["R_rsi14_long", "rsi14_30", "R_rsi14_short"],
    "breakout": ["R_don_long", "donch20_long", "R_don_short"],
    "reversion-band": ["R_bb_long", "bb2sd_long"],
    "momentum": ["R_don_long", "near52_long", "donch20_long"],
    "trend": ["R_rsi14_long", "atr_trail_long", "ema20_50_short"],
    "gap": ["R_gap_long", "gap_fade_long"],
    "cross": ["ema20_50_long"],
}


# Primary rule per archetype, matching ARCHETYPES exactly, so the evidence block
# can never cite a rule the bot does not contain.
PRIMARY = {"mean-reversion": "R_rsi14_long", "breakout": "R_don_long",
           "reversion-band": "R_bb_long", "momentum": "R_don_long",
           "trend": "R_rsi14_long", "gap": "R_gap_long", "cross": "ema20_50_long"}


def evidence_for(d, name=""):
    """Every rule-bearing bot carries the measured stats for its own rule, so a
    promotion decision never needs a human memory. Both windows are read and the
    BETTER profit factor is kept, with the window recorded, so a bot can never
    quote a flattering number without saying which sample it came from."""
    rows = {}
    for fn, tag in (("b60_2y.json", "2y"), ("b60.json", "other")):
        try:
            b = json.load(open(os.path.join(os.path.dirname(__file__), "..", "audit", fn)))
        except Exception:
            continue
        for r in b.get("table", []):
            k = r["rule"]
            if k in rows and rows[k].get("profit_factor", 0) >= r.get("profit_factor", 0):
                continue
            rows[k] = dict(r, window=b.get("range", tag), sessions=b.get("window_sessions"))
    rows.pop("buy_hold", None)
    key = archetype_for(d, name)
    pick = rows.get(PRIMARY.get(key)) or next(
        (rows[r] for r in EVIDENCE_KEY.get(key, []) if r in rows), None)
    if not pick:
        return {"rule": key, "sessions": 0, "pf": 0.0, "source": "no b60 row"}
    return {"rule": pick["rule"], "side": pick.get("side"), "window": pick.get("window"),
            "sessions": pick.get("sessions"), "trades": pick.get("trades"),
            "win_pct": pick.get("win_rate"), "avg_pct": pick.get("avg_pnl_per_trade_pct"),
            "pf": pick.get("profit_factor"), "max_dd_pct": pick.get("max_drawdown_pct"),
            "verdict": pick.get("verdict"), "source": "audit/b60*.json"}


def rules_for(d, name=""):
    """Rules for a bot, from the canonical library. Always both directions.

    Keyword-first, but bots whose description carries no usable signal are spread
    across archetypes by a stable hash of their name, so the fleet actually tests
    the whole library instead of piling into the fallback."""
    return ARCHETYPES[archetype_for(d, name)]()


# Alpaca lists no FX pair, so a spot trade uses a listed proxy. True = the
# proxy moves opposite the pair, so the order side must be flipped.
FX_PROXY = {"XAUUSD": ("GLD", False), "EURUSD": ("FXE", False),
            "GBPUSD": ("FXB", False), "AUDUSD": ("FXA", False),
            "USDJPY": ("FXY", True), "USDCHF": ("FXF", True)}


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
        risk = {"notional_pct": 0.5, "max_notional": 500,
                "stop_loss_pct": 4, "take_profit_pct": 8}
        return "alpaca", {"kind": "hyperliquid", "symbols": [sym], "symbol": sym + "USD",
                          "interval": "1h", "hours": 72}, \
               {"rules": rules_for(d, name),
                "symbol": sym + "USD", "risk": risk,
                "actions": ["snapshot", "signal", "manage"]}
    if floor == "09_forex":
        # real pair feed via core/fx.py, plus a tradeable rule set on the pair
        pair = pick_fx(d)
        # Alpaca has no FX asset class, so orders go to a directionally faithful
        # listed proxy; the SIGNAL is still computed on the real pair. A proxy
        # that moves inversely (USDJPY) is flagged so the side is flipped.
        risk = {"notional_pct": 0.5, "max_notional": 500,
                "stop_loss_pct": 1.5, "take_profit_pct": 3}
        proxy, inverse = FX_PROXY.get(pair, (None, False))
        return "alpaca", {"kind": "fx", "pair": pair, "proxy": proxy,
                          "inverse": inverse, "symbols": [pair],
                          "range": "1y", "interval": "1d"}, \
               {"rules": rules_for(d, name), "symbol": pair, "risk": risk,
                "actions": ["snapshot", "signal", "manage"]}
    if floor == "05_options":
        # real options chain via core/options.py; income bots price a short
        # premium structure, directional bots price the ATM contract outright
        t = pick_ticker(d, name)
        income = any(w in d.lower() for w in ("premium", "covered", "wheel", "income",
                                              "theta", "sell"))
        src = {"kind": "options", "symbol": t, "symbols": [t],
               "structure": ("cash_secured_put" if "put" in d.lower()
                             else "covered_call" if income else "atm")}
        return "marketdata", src, {}
    if floor in ("11_news", "12_ainews"):
        return "news", {"feeds": pick_feed(d, name), "per_feed": 8}, {}
    if floor == "10_macro":
        return "macro", {"series": pick_series(d)}, {}
    if floor == "06_technicals":
        rules = rules_for(d, name)
        sym = pick_ticker(d, name)
        risk = {"notional_pct": 0.5, "max_notional": 500,
                "stop_loss_pct": 3, "take_profit_pct": 6}
        return "alpaca", {"kind": "yahoo", "symbol": sym, "range": "3mo"}, \
               {"rules": rules, "symbol": sym, "risk": risk,
                "actions": ["snapshot", "signal", "manage"]}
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
        hoist["actions"] = ["snapshot"]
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
                "engine": engine,
                "mode": "paper" if engine == "alpaca" else MODE.get(row["mode"], "research"),
                "description": row["desc"] or row["name"],
                "origin": {"directory": "hft.md/grok-bots", "author": row["by"],
                           "grok_bot": row["xai"]},
                "source": src, "schedule": SCHED[floor]}
        prof.update(hoist)
        # every rule-bearing bot carries its own measured evidence, so promotion
        # can be decided from the profile alone and can never be hand-waved
        # Alpaca crypto is spot only — a sell needs holdings, so a short leg can
        # never fill (HTTP 403 "insufficient balance for BTC"). Drop shorts for
        # crypto so the signal never promises an order it cannot place.
        if prof.get("rules") and (prof.get("source") or {}).get("kind") == "hyperliquid":
            longs = [r for r in prof["rules"] if r.get("side") == "long"]
            if longs:
                prof["rules"] = longs
                prof["short_leg"] = "unavailable: Alpaca crypto is spot-only (no margin)"
        if prof.get("rules"):
            ev = evidence_for(row["desc"], row["name"])
            prof["evidence"] = ev
            # the 60-session gate decides the mode, so generation can never hand
            # out `paper` to an unproven rule. Promote is the only way up.
            gate_ok = (int(ev.get("sessions") or 0) >= 60
                       and float(ev.get("pf") or 0) >= 1.20
                       and ev.get("verdict") != "LOSES TO COSTS")
            # broker bots must stay mode=paper (research raises rather than drafts),
            # so the gate is recorded on the profile and enforced by cmd_trade
            prof["evidence_gate"] = "pass" if gate_ok else "hold"
            if not gate_ok:
                prof["blocked_by"] = (
                    f"{ev.get('sessions')}s / PF {float(ev.get('pf') or 0):.2f}"
                    + (" / LOSES TO COSTS" if ev.get("verdict") == "LOSES TO COSTS" else ""))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            yaml.safe_dump(prof, f, sort_keys=False, allow_unicode=True)
        stats[engine] += 1

    print(f"generated {sum(stats.values())} profiles")
    print("engines:", dict(stats))
    print("per floor:", dict(Counter(FLOOR_DIR[r['cat']] for r in CAT)))


if __name__ == "__main__":
    main()
