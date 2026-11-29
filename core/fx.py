"""fx.py — REAL FX spot + OHLC for majors and XAUUSD.

Why this module exists
  Two forex-floor bots were being handed equity-style Yahoo lookups. `EURUSD=X`
  happens to work on Yahoo, but `XAUUSD=X` is a 404 — so the gold desk silently
  died. This module owns the pair->source mapping and raises FxError instead of
  falling through to an equity quote.

Sources (all verified live; HTTP codes recorded next to each call)
  spot   : Yahoo `{PAIR}=X` chart meta             -> 200 for EURUSD=X, USDJPY=X, GBPUSD=X
           XAUUSD has no Yahoo symbol (404 for XAUUSD=X / XAU=X), so gold spot comes
           from api.gold-api.com/price/XAU        -> 200, USD/oz
  fallback: api.frankfurter.dev/v1 (ECB refs)      -> 200, fiat only, daily
  ohlc   : Yahoo `{PAIR}=X`                        -> 200
           XAUUSD intraday OHLC from COMEX `GC=F`  -> 200 (front-month gold future)

Yahoo FX quotes are 24/5 and 1-2 min delayed but they are the real interbank
mid, which is all a research desk needs. Nothing here is synthetic.
"""
import datetime, json, urllib.error, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0"}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart"
GOLD = "https://api.gold-api.com/price"
FRANK = "https://api.frankfurter.dev/v1"

# pair -> (yahoo symbol or None, frankfurter base, frankfurter quote)
METALS = {"XAU": "XAU", "XAG": "XAG"}
FIAT = {"USD", "EUR", "JPY", "GBP", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK",
        "DKK", "CNY", "HKD", "SGD", "ZAR", "MXN", "TRY", "PLN", "CZK", "HUF",
        "INR", "BRL", "KRW", "ILS", "THB", "MYR", "PHP", "IDR", "ISK", "RON"}
RANGES = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"}
TFS = {"1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk",
       "1mo", "3mo"}


class FxError(RuntimeError):
    """Raised when a pair has no live source or the source fails."""


# ------------------------------------------------------------------ helpers
def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise FxError(f"HTTP {e.code} from {url.split('?')[0]}") from None
    except urllib.error.URLError as e:
        raise FxError(f"network error: {e}") from None
    except ValueError:
        raise FxError(f"non-JSON response from {url.split('?')[0]}") from None


def norm(pair):
    """'eur/usd', 'eurusd', 'EUR-USD' -> ('EUR','USD')."""
    p = str(pair or "").strip().upper()
    for junk in ("/", "-", "_", " "):
        p = p.replace(junk, "")
    if len(p) != 6:
        raise FxError(f"{pair!r} is not a 6-letter FX pair (e.g. EURUSD, XAUUSD)")
    base, quote = p[:3], p[3:]
    for leg in (base, quote):
        if leg not in FIAT and leg not in METALS:
            raise FxError(f"unknown currency {leg!r} in {pair!r}")
    return base, quote


def _yahoo_symbol(base, quote):
    """Yahoo FX symbol, or None when Yahoo has no listing for the pair."""
    if base in METALS or quote in METALS:
        return None                            # handled by gold-api / GC=F
    return f"{base}{quote}=X"


def _chart(sym, rng, tf):
    if rng not in RANGES:
        raise FxError(f"bad range {rng!r} (allowed: {sorted(RANGES)})")
    if tf not in TFS:
        raise FxError(f"bad timeframe {tf!r} (allowed: {sorted(TFS)})")
    d = _get(f"{YAHOO}/{urllib.parse.quote(sym)}?range={rng}&interval={tf}")
    res = (d.get("chart") or {}).get("result") or []
    if not res:
        err = ((d.get("chart") or {}).get("error") or {}).get("description", "no data")
        raise FxError(f"yahoo {sym}: {err}")
    return res[0]


def _gold_spot(code):
    d = _get(f"{GOLD}/{code}")
    px = d.get("price")
    if not px:
        raise FxError(f"gold-api returned no price for {code}")
    return float(px)


def _gold_spot_vs_usd(base, quote):
    """XAUUSD -> USD/oz. Metal against a non-USD leg is crossed off the USD price."""
    if base in METALS and quote == "USD":
        return _gold_spot(METALS[base])
    if quote in METALS and base == "USD":
        return 1.0 / _gold_spot(METALS[quote])
    if base in METALS:
        return _gold_spot(METALS[base]) / rate(f"{quote}USD")["rate"]
    return rate(f"USD{quote}")["rate"] / _gold_spot(METALS[quote])


# --------------------------------------------------------------------- API
def rate(pair):
    """Live spot for `pair` -> dict(base, quote, pair, rate, source, asof, ...).

    Raises FxError if the pair has no live source. Never returns a stock price.
    """
    base, quote = norm(pair)
    pair = base + quote
    if base == quote:
        raise FxError(f"{pair} is degenerate (1.0)")

    if base in METALS or quote in METALS:
        if base in METALS and quote in METALS:
            raise FxError(f"{pair} needs a fiat leg (metal-vs-metal not supported)")
        px = _gold_spot_vs_usd(base, quote)
        src = "api.gold-api.com"
        asof = None
    else:
        sym = _yahoo_symbol(base, quote)
        try:
            res = _chart(sym, "1d", "1d")
            px = (res.get("meta") or {}).get("regularMarketPrice")
            if not px:
                closes = [c for c in (res["indicators"]["quote"][0]["close"] or []) if c]
                px = closes[-1] if closes else None
            asof = (res.get("meta") or {}).get("regularMarketTime")
            src = "yahoo"
        except FxError:
            px, asof, src = None, None, None

        if not px:                              # fiat fallback: ECB reference rates
            d = _get(f"{FRANK}/latest?base={base}&symbols={quote}")
            px = ((d.get("rates") or {}).get(quote))
            asof = d.get("date")
            src = "frankfurter.dev (ECB)"
            if not px:
                raise FxError(f"no live rate for {pair} on yahoo or frankfurter")

    px = float(px)
    if px <= 0:
        raise FxError(f"non-positive rate for {pair}: {px}")
    return {"pair": pair, "base": base, "quote": quote, "rate": px,
            "source": src, "asof": asof,
            "inverse": round(1.0 / px, 6),
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}


def ohlc(pair, rng="1mo", tf="1d"):
    """Real OHLC series -> [(ts, o, h, l, c), ...]. Raises FxError on failure."""
    base, quote = norm(pair)
    sym = _yahoo_symbol(base, quote)
    if sym is None:
        if rng not in RANGES or tf not in TFS:
            raise FxError(f"bad range/timeframe {rng}/{tf}")
        if base in METALS and quote == "USD":
            sym = "GC=F"                        # COMEX front month tracks XAU closely
        elif base == "USD" and quote in METALS:
            sym = "SI=F" if quote == "XAG" else "GC=F"
        else:
            raise FxError(f"no OHLC series for {base}{quote} (metal crosses are spot-only)")
    res = _chart(sym, rng, tf)
    q = (res.get("indicators") or {}).get("quote") or [{}]
    q = q[0]
    ts = res.get("timestamp") or []
    o, h, l, c = (q.get(k) or [] for k in ("open", "high", "low", "close"))
    rows = [(t, a, b, d, e) for t, a, b, d, e in zip(ts, o, h, l, c)
            if None not in (t, a, b, d, e)]
    if not rows:
        raise FxError(f"no OHLC rows for {base}{quote} ({rng}/{tf})")
    return rows


def pairs():
    """The liquid set this desk actually quotes, including gold and silver."""
    return [f"{b}{q}" for b in ("EUR", "GBP", "AUD", "USD", "XAU", "XAG")
            for q in ("USD", "JPY", "CHF", "GBP", "EUR") if b != q]


def summary(pair):
    """Compact desk view: spot, 1d/1w change, 20d range."""
    r = rate(pair)
    rows = ohlc(r["pair"], "1mo", "1d")
    closes = [x[4] for x in rows]
    last = closes[-1]
    chg = lambda n: round((r["rate"] / closes[-n] - 1) * 100, 2) if len(closes) > n else None
    return {"pair": r["pair"], "rate": r["rate"], "source": r["source"],
            "change_1d_pct": chg(1), "change_1w_pct": chg(5),
            "high_20d": round(max(closes), 6), "low_20d": round(min(closes), 6),
            "bars": len(closes), "asof": r["ts"]}


def check():
    r = rate("EURUSD")
    g = rate("XAUUSD")
    return (f"fx EURUSD {r['rate']:.5f} ({r['source']}), "
            f"XAUUSD {g['rate']:.2f} ({g['source']})")
