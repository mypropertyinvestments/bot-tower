"""marketdata.py — quotes/bars across Yahoo, gold-api, CoinGecko, Hyperliquid, jup,
Alpaca options chains and real FX.

kind=options and kind=fx are owned by core/options.py and core/fx.py. Both raise
instead of quietly returning an equity quote, so an options/forex bot can no longer
look healthy while showing a stock price.
"""
import json, os, time, urllib.request

UA = {"User-Agent": "Mozilla/5.0"}

def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def check():
    p = _get("https://api.gold-api.com/price/XAG")
    return f"XAG ${p['price']}"

def yahoo(sym, rng="5d", tf="1d"):
    return _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={tf}")

def yahoo_close(sym, rng="5d", tf="1d"):
    d = yahoo(sym, rng, tf)
    r = d["chart"]["result"][0]
    return [x for x in r["indicators"]["quote"][0]["close"] if x is not None]

def yahoo_ohlc(sym, rng="5d", tf="1d"):
    """Return [(ts, close), ...] with nulls dropped — needed for lookahead-free replay."""
    d = yahoo(sym, rng, tf)
    r = d["chart"]["result"][0]
    ts = r["timestamp"]
    closes = r["indicators"]["quote"][0]["close"]
    return [(t, c) for t, c in zip(ts, closes) if c is not None]

def metal(which="XAG"):
    return _get(f"https://api.gold-api.com/price/{which}")

def cg_price(ids):
    return _get(f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd&include_24hr_change=true")

def crypto_price(coin_or_pair):
    """Last crypto trade as a float, for sizing and for placing protective stops.

    Yahoo serves no BTCUSD, so without this every crypto order sizes to zero and
    lands as a naked fractional order with no stop and no target."""
    c = str(coin_or_pair).upper().replace("/", "").replace("USD", "")
    try:
        body = json.dumps({"type": "allMids"}).encode()
        req = urllib.request.Request("https://api.hyperliquid.xyz/info", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            mids = json.loads(r.read().decode())
        if c in mids:
            return float(mids[c])
    except Exception:
        pass
    bars = hl_candles(c, "1h", 2)
    return float(bars[-1]["c"])


def hl_candles(coin, interval="1h", hours=48):
    """Return a LIST of candle dicts. The bundled skill client prints a human text
    report, so prefer the JSON API and only fall back to it if the API fails."""
    body = json.dumps({"type": "candleSnapshot",
                       "req": {"coin": coin, "interval": interval,
                               "startTime": int((time.time() - hours * 3600) * 1000)}}).encode()
    try:
        req = urllib.request.Request("https://api.hyperliquid.xyz/info", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        if isinstance(data, list) and data:
            return data
    except Exception:
        pass
    # last resort: the skill script, parsed out of its text table
    try:
        import subprocess
        p = os.path.expanduser(
            "~/.hermes/skills/blockchain/hyperliquid/scripts/hyperliquid_client.py")
        if os.path.exists(p):
            r = subprocess.run(["python3", p, "candles", coin, "--interval", interval,
                                "--hours", str(hours)], capture_output=True, text=True, timeout=60)
            rows = []
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 6 and parts[0].count("-") == 2:
                    try:
                        rows.append({"t": parts[0] + " " + parts[1], "o": parts[2],
                                     "h": parts[3], "l": parts[4], "c": parts[5]})
                    except (IndexError, ValueError):
                        continue
            return rows
    except Exception:
        pass
    return []

def jup_token(mint_or_sym):
    return _get(f"https://lite-api.jup.ag/tokens/v2/search?query={mint_or_sym}")

def _importer():
    """Import the options/fx modules however the caller's sys.path is set."""
    try:
        from core import options as _o, fx as _f
        return _o, _f
    except ImportError:
        import options as _o, fx as _f
        return _o, _f


def options_snapshot(sym, src):
    """Chain summary plus the premium-selling candidate the profile asked for."""
    o, _ = _importer()
    days = int(src.get("days") or 45)
    out = {"chain": o.summary(sym, days=days)}
    want = str(src.get("structure") or src.get("option_intent") or "").lower()
    n = int(src.get("contracts") or 1)
    if want in ("income", "covered_call", "cc", "call", "both", ""):
        try:
            out["covered_call"] = o.covered_call(sym, contracts=n)
        except o.OptionsError as e:
            out["covered_call"] = f"error: {e}"
    if want in ("income", "cash_secured_put", "csp", "put", "both"):
        try:
            out["cash_secured_put"] = o.cash_secured_put(sym, contracts=n)
        except o.OptionsError as e:
            out["cash_secured_put"] = f"error: {e}"
    return out


def fx_snapshot(sym, src):
    """Spot + change/range summary for one pair, with a real OHLC sample."""
    _, f = _importer()
    s = f.summary(sym)
    rows = f.ohlc(sym, src.get("range_fx") or "1mo", src.get("tf") or "1d")
    s["last_bars"] = [[r[0], r[4]] for r in rows[-5:]]
    return s


def run(p):
    src = p.get("source", {})
    kind = src.get("kind", "yahoo")
    syms = src.get("symbols", [])
    out = {}
    if kind == "options":
        for s in syms:
            try:
                out[s] = options_snapshot(s, src)
            except Exception as e:
                out[s] = f"error: {e}"
    elif kind == "fx":
        for s in syms:
            try:
                out[s] = fx_snapshot(s, src)
            except Exception as e:
                out[s] = f"error: {e}"
    else:
        for s in syms:
            try:
                if kind == "yahoo":   out[s] = yahoo_close(s, src.get("range","5d"))[-3:]
                elif kind == "metal": out[s] = metal(s)
                elif kind == "coingecko": out[s] = cg_price(s)
                elif kind == "hyperliquid":
                    bars = hl_candles(s, src.get("interval", "1h"), src.get("hours", 48))
                    out[s] = {"bars": len(bars),
                              "last_close": bars[-1].get("c") if bars else None,
                              "closes": [b.get("c") for b in bars[-24:]]}
                elif kind == "jup":   out[s] = jup_token(s)[:1] if isinstance(jup_token(s), list) else jup_token(s)
                else:
                    raise ValueError(f"unknown source kind {kind!r}")
            except Exception as e:
                out[s] = f"error: {e}"
            time.sleep(1.0)
    return {"bot": p.get("name"), "kind": kind, "data": out}
