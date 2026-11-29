"""options.py — REAL listed-options chain engine (Alpaca options market data v1beta1).

Why this module exists
  The 19 options-floor bots were fed equity quotes via kind=yahoo, so nothing on the
  floor ever touched a strike, an expiry or a premium. This module reads the real
  chain and either works or raises — it never silently degrades to a stock price.

Feed facts (verified live, HTTP codes in the docstring below)
  GET /v1beta1/options/snapshots/{underlying}?feed=indicative   -> 200
  GET /v1beta1/options/bars?symbols={occ}                        -> 200
  feed=opra -> 403 "OPRA agreement is not signed" on this account, so the snapshot
  payload carries NO impliedVolatility / greeks fields. We therefore compute IV
  (Black-Scholes, bisection on the mid) and the greeks ourselves from the quoted
  bid/ask. That is real maths on real quotes, not a fabricated vendor field.
  strike_gte/strike_lte are NOT valid snapshot params (400) — filter client-side.

Contract identity comes from the OCC symbol, e.g. AAPL261218C00205000:
  root=variable, yymmdd, C/P, strike*1000. Parsing it means no extra contract call.
"""
import json, math, re, time

from core import alpaca

SNAPS = "https://data.alpaca.markets/v1beta1/options/snapshots"
BARS = "https://data.alpaca.markets/v1beta1/options/bars"
# Data endpoints live on data.alpaca.markets; orders stay on paper-api.alpaca.markets
# (reached through alpaca._req), so nothing here can hit the live trading API.
FEED = "indicative"          # opra needs a signed agreement (403 without it)
RISK_FREE = 0.04             # annualised, used only for IV inversion + greeks
OCC_RE = re.compile(r"^([A-Z][A-Z0-9.]*?)(\d{6})([CP])(\d{8})$")
MAX_PAGES = 12


class OptionsError(RuntimeError):
    """Raised when the options feed is unavailable or unusable."""


# ---------------------------------------------------------------- primitives
def _norm(x):
    return str(x or "").strip().upper()


def _req(url):
    r = alpaca._req(url)
    if isinstance(r, dict) and "_error" in r:
        raise OptionsError(f"alpaca options {r['_error']}: {str(r.get('_body'))[:200]}")
    return r


def parse_occ(occ):
    """'AAPL261218C00205000' -> dict(root, expiry, type, strike). None if unparseable."""
    m = OCC_RE.match(_norm(occ))
    if not m:
        return None
    root, ymd, cp, raw = m.groups()
    try:
        expiry = f"20{ymd[0:2]}-{ymd[2:4]}-{ymd[4:6]}"
        strike = int(raw) / 1000.0
    except ValueError:
        return None
    return {"root": root, "expiry": expiry,
            "type": "call" if cp == "C" else "put", "strike": strike}


def _occ(root, expiry, ctype, strike):
    cp = "C" if ctype == "call" else "P"
    return f"{root}{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}{cp}{int(round(strike * 1000)):08d}"


def dte(expiry, today=None):
    y, m, d = (int(v) for v in expiry.split("-"))
    now = today or time.gmtime()
    return max(0, int((time.mktime((y, m, d, 21, 0, 0, 0, 0, 0)) -
                       time.mktime((now[0], now[1], now[2], 21, 0, 0, 0, 0, 0))) / 86400))


# ------------------------------------------------------------ black-scholes
def _ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs_price(S, K, T, sigma, ctype, r=RISK_FREE):
    if T <= 0 or sigma <= 0:
        return max(0.0, (S - K) if ctype == "call" else (K - S))
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    if ctype == "call":
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def implied_vol(price, S, K, T, ctype, r=RISK_FREE):
    """Bisection IV. None when the quote is outside no-arbitrage bounds."""
    if not price or price <= 0 or T <= 0:
        return None
    lo, hi = 1e-4, 5.0
    if bs_price(S, K, T, hi, ctype, r) < price:
        return None
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if bs_price(S, K, T, mid, ctype, r) < price:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-6:
            break
    return round(0.5 * (lo + hi), 4)


def greeks(S, K, T, sigma, ctype, r=RISK_FREE):
    """Analytic greeks (delta/gamma/vega/theta). Zeros when sigma/T is unusable."""
    if not sigma or T <= 0:
        return {"delta": None, "gamma": None, "vega": None, "theta": None}
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    disc = math.exp(-r * T)
    gamma = _npdf(d1) / (S * sq)
    vega = S * _npdf(d1) * math.sqrt(T) / 100.0
    if ctype == "call":
        delta = _ncdf(d1)
        theta = (-S * _npdf(d1) * sigma / (2 * math.sqrt(T)) - r * K * disc * _ncdf(d2)) / 365.0
    else:
        delta = _ncdf(d1) - 1.0
        theta = (-S * _npdf(d1) * sigma / (2 * math.sqrt(T)) + r * K * disc * _ncdf(-d2)) / 365.0
    return {"delta": round(delta, 4), "gamma": round(gamma, 6),
            "vega": round(vega, 4), "theta": round(theta, 4)}


# ------------------------------------------------------------------ data
def spot(symbol):
    """Live underlying price from the equity snapshot; daily bar as fallback."""
    symbol = _norm(symbol)
    r = _req(f"https://data.alpaca.markets/v2/stocks/snapshots?symbols={symbol}&feed=iex")
    snap = (r or {}).get(symbol) or {}
    for path in (("latestTrade", "p"), ("dailyBar", "c"), ("minuteBar", "c"), ("prevDailyBar", "c")):
        node = snap.get(path[0]) or {}
        px = node.get(path[1])
        if px:
            return float(px)
    raise OptionsError(f"no underlying price for {symbol}")


def _snap_pages(symbol, expiry_from=None, expiry_to=None, ctype=None):
    """Page the snapshot endpoint; yields (occ, snapshot) pairs."""
    q = [f"feed={FEED}", "limit=1000"]
    if ctype in ("call", "put"):
        q.append(f"type={ctype}")
    if expiry_from:
        q.append(f"expiration_date_gte={expiry_from}")
    if expiry_to:
        q.append(f"expiration_date_lte={expiry_to}")
    base = f"{SNAPS}/{symbol}?" + "&".join(q)
    token, pages = None, 0
    while pages < MAX_PAGES:
        url = base + (f"&page_token={token}" if token else "")
        d = _req(url)
        snaps = (d or {}).get("snapshots") or {}
        for occ, s in snaps.items():
            yield occ, s
        token = (d or {}).get("next_page_token")
        pages += 1
        if not token:
            break


def _quote(p):
    """(bid, ask, mid, spread) from a snapshot's latestQuote, or Nones."""
    q = p.get("latestQuote") or {}
    try:
        bid = float(q["bp"]) if q.get("bp") else None
        ask = float(q["ap"]) if q.get("ap") else None
    except (TypeError, ValueError):
        bid = ask = None
    mid = round((bid + ask) / 2, 4) if (bid and ask) else None
    spread = round(ask - bid, 4) if (bid and ask) else None
    return bid, ask, mid, spread


def chain(symbol, days=60, ctype=None, min_bid=0.01):
    """Real chain for `symbol`: strikes, expiries, IV, greeks, bid/ask.

    Raises OptionsError rather than returning an empty shell.
    """
    symbol = _norm(symbol)
    if not symbol:
        raise OptionsError("chain(symbol) needs a symbol")
    today = time.strftime("%Y-%m-%d", time.gmtime())
    horizon = time.strftime("%Y-%m-%d", time.gmtime(time.time() + days * 86400))
    S = spot(symbol)

    contracts, expiries, strikes = [], set(), set()
    for occ, snap in _snap_pages(symbol, today, horizon, ctype):
        meta = parse_occ(occ)
        if not meta:
            continue
        bid, ask, mid, spread = _quote(snap)
        if bid is None and ask is None:
            continue                                        # no two-sided quote at all
        if (bid or 0) < min_bid and (ask or 0) < min_bid:
            continue                                        # dust
        d = dte(meta["expiry"])
        T = d / 365.0
        sigma = implied_vol(mid, S, meta["strike"], T, meta["type"]) if mid else None
        g = greeks(S, meta["strike"], T, sigma, meta["type"]) if sigma else \
            {"delta": None, "gamma": None, "vega": None, "theta": None}
        tr = snap.get("latestTrade") or {}
        contracts.append({
            "occ": occ, "type": meta["type"], "strike": meta["strike"],
            "expiry": meta["expiry"], "dte": d,
            "bid": bid, "ask": ask, "mid": mid, "spread": spread,
            "iv": sigma, "delta": g["delta"], "gamma": g["gamma"],
            "vega": g["vega"], "theta": g["theta"],
            "last": tr.get("p"), "volume": (snap.get("dailyBar") or {}).get("v"),
        })
        expiries.add(meta["expiry"])
        strikes.add(meta["strike"])

    if not contracts:
        raise OptionsError(
            f"no quoted option contracts for {symbol} in the next {days}d (feed={FEED})")
    contracts.sort(key=lambda c: (c["expiry"], c["type"], c["strike"]))
    return {
        "symbol": symbol, "spot": S, "feed": FEED, "asof": int(time.time()),
        "expiries": sorted(expiries), "strikes": sorted(strikes),
        "count": len(contracts), "contracts": contracts,
        "note": "IV/greeks are computed from the mid quote (BS, r=%.2f), "
                "not vendor-supplied — the indicative feed carries no greeks." % RISK_FREE,
    }


def bars(occ_symbol, rng_days=30, tf="1Day"):
    """Historical option bars -> [(ts, close), ...] for one OCC contract."""
    occ = _norm(occ_symbol)
    if not OCC_RE.match(occ):
        raise OptionsError(f"{occ_symbol!r} is not an OCC option symbol (e.g. AAPL261218C00205000)")
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - rng_days * 86400))
    d = _req(f"{BARS}?symbols={occ}&timeframe={tf}&limit=1000&start={start}")
    rows = ((d or {}).get("bars") or {}).get(occ) or []
    out = [(b["t"], float(b["c"])) for b in rows if b.get("c") is not None]
    if not out:
        raise OptionsError(f"no bars for {occ} over {rng_days}d")
    return out


def atm(symbol, expiry=None, ctype="call"):
    """Contract whose strike is nearest the spot, on `expiry` or the closest one."""
    ch = chain(symbol, days=45, ctype=ctype)
    exp = expiry or ch["expiries"][0]
    if exp not in ch["expiries"]:
        raise OptionsError(f"{exp} not quoted for {ch['symbol']} (have {ch['expiries'][:5]})")
    pool = [c for c in ch["contracts"] if c["expiry"] == exp and c["type"] == ctype]
    if not pool:
        raise OptionsError(f"no {ctype} quotes on {exp} for {ch['symbol']}")
    best = min(pool, key=lambda c: abs(c["strike"] - ch["spot"]))
    return dict(best, symbol=ch["symbol"], spot=ch["spot"])


# ------------------------------------------------- premium-selling candidates
def _annualised(premium, collateral, days):
    """Annualised return on collateral, in percent. None on a degenerate input."""
    if not premium or not collateral or days <= 0:
        return None
    return round(premium / collateral * (365.0 / days) * 100.0, 2)


def _pick(pool, spot, ctype, target_delta, min_strike_pct, max_strike_pct):
    """Closest-to-target-delta contract inside a moneyness band, else closest strike."""
    band = [c for c in pool
            if min_strike_pct <= c["strike"] / spot <= max_strike_pct and c["bid"]]
    if band:
        if target_delta is not None:
            with_d = [c for c in band if c.get("delta") is not None]
            if with_d:
                return min(with_d, key=lambda c: abs(abs(c["delta"]) - target_delta))
        return min(band, key=lambda c: abs(c["strike"] - spot * (1 + (0.05 if ctype == "call" else -0.05))))
    quoted = [c for c in pool if c["bid"]]
    if not quoted:
        raise OptionsError("no bid-side quotes to sell against")
    return min(quoted, key=lambda c: abs(c["strike"] - spot))


def candidate(symbol, ctype, contracts=1, target_delta=0.30, min_days=7, max_days=60):
    """Real covered-call (call) or cash-secured-put (put) candidate.

    Premium uses the BID (what a seller actually receives), collateral is the real
    cost of the position, and the annualised figure is on that collateral.
    """
    symbol = _norm(symbol)
    if ctype not in ("call", "put"):
        raise OptionsError("ctype must be 'call' or 'put'")
    ch = chain(symbol, days=max_days, ctype=ctype)
    pool = [c for c in ch["contracts"] if min_days <= c["dte"] <= max_days]
    if not pool:
        raise OptionsError(f"no {ctype} with {min_days}-{max_days} DTE for {symbol}")
    c = _pick(pool, ch["spot"], ctype,
              target_delta,
              0.92 if ctype == "call" else 0.75,
              1.30 if ctype == "call" else 1.02)
    premium = c["bid"]
    # roll forward to a quote that actually has a bid — a zero bid is not a premium
    if not premium:
        for later in ch["expiries"]:
            alt = [x for x in ch["contracts"]
                   if x["expiry"] == later and x["type"] == ctype and x["bid"] and
                   abs(x["strike"] - c["strike"]) <= ch["spot"] * 0.02]
            if alt:
                c = min(alt, key=lambda x: abs(x["strike"] - c["strike"]))
                premium = c["bid"]
                break
    if not premium:
        raise OptionsError(f"{symbol} {ctype} {c['strike']} has no bid; cannot price premium")

    spot_px = ch["spot"]
    if ctype == "call":
        collateral = spot_px * 100 * contracts           # 100 shares per contract
        kind, structure = "covered_call", "long 100 shares + sell 1 call"
    else:
        collateral = c["strike"] * 100 * contracts        # cash securing the assignment
        kind, structure = "cash_secured_put", "sell 1 put, hold strike*100 cash"

    total = round(premium * 100 * contracts, 2)
    return {
        "kind": kind, "symbol": symbol, "structure": structure,
        "contracts": contracts, "occ": c["occ"], "expiry": c["expiry"], "dte": c["dte"],
        "strike": c["strike"], "spot": spot_px, "bid": c["bid"], "ask": c["ask"],
        "mid": c["mid"], "iv": c["iv"], "delta": c["delta"],
        "premium_per_contract": round(premium, 4), "premium_total": total,
        "collateral": round(collateral, 2),
        "return_on_collateral_pct": round(total / collateral * 100, 2) if collateral else None,
        "annualised_return_pct": _annualised(total, collateral, c["dte"]),
        "if_assigned": (round((c["strike"] - spot_px) * 100 * contracts + total, 2)
                        if ctype == "put" else None),
        "breakeven": round(c["strike"] - premium, 4) if ctype == "put"
                     else round(spot_px - premium, 4),
        "feed": FEED,
    }


def covered_call(symbol, contracts=1, target_delta=0.30, min_days=7, max_days=60):
    return candidate(symbol, "call", contracts, target_delta, min_days, max_days)


def cash_secured_put(symbol, contracts=1, target_delta=0.30, min_days=7, max_days=60):
    return candidate(symbol, "put", contracts, target_delta, min_days, max_days)


# -------------------------------------------------------------------- misc
def summary(symbol, days=45):
    """Compact chain view for a marketdata bot: ATM strikes + term structure."""
    ch = chain(symbol, days=days)
    out = []
    for exp in ch["expiries"][:3]:
        row = {"expiry": exp, "dte": dte(exp)}
        for ctype in ("call", "put"):
            pool = [c for c in ch["contracts"] if c["expiry"] == exp and c["type"] == ctype]
            if pool:
                a = min(pool, key=lambda c: abs(c["strike"] - ch["spot"]))
                row[ctype] = {"strike": a["strike"], "mid": a["mid"],
                              "iv": a["iv"], "delta": a["delta"]}
        out.append(row)
    return {"symbol": ch["symbol"], "spot": ch["spot"], "count": ch["count"],
            "expiries": ch["expiries"][:5], "atm": out, "asof": ch["asof"]}


def check():
    ch = chain("AAPL", days=21)
    a = min(ch["contracts"], key=lambda c: abs(c["strike"] - ch["spot"]))
    return (f"options {ch['symbol']} spot ${ch['spot']:.2f} "
            f"{ch['count']} quoted contracts / {len(ch['expiries'])} expiries "
            f"(ATM {a['strike']} {a['type']} bid {a['bid']} iv {a['iv']})")
