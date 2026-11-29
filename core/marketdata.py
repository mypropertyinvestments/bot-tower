"""marketdata.py — quotes/bars across Yahoo, gold-api, CoinGecko, Hyperliquid, jup.ag."""
import json, time, urllib.request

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

def hl_candles(coin, interval="1h", hours=48):
    """Uses the hyperliquid skill client if present, else public POST API."""
    try:
        import subprocess, os
        p = os.path.expanduser("~/.hermes/skills/blockchain/hyperliquid/scripts/hyperliquid_client.py")
        if os.path.exists(p):
            r = subprocess.run(["python3", p, "candles", coin, "--interval", interval,
                                "--hours", str(hours)], capture_output=True, text=True, timeout=60)
            return r.stdout
    except Exception:
        pass
    body = json.dumps({"type": "candleSnapshot",
                       "req": {"coin": coin, "interval": interval, "startTime": int((time.time()-hours*3600)*1000)}}).encode()
    req = urllib.request.Request("https://api.hyperliquid.xyz/info", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def jup_token(mint_or_sym):
    return _get(f"https://lite-api.jup.ag/tokens/v2/search?query={mint_or_sym}")

def run(p):
    src = p.get("source", {})
    kind = src.get("kind", "yahoo")
    syms = src.get("symbols", [])
    out = {}
    for s in syms:
        try:
            if kind == "yahoo":   out[s] = yahoo_close(s, src.get("range","5d"))[-3:]
            elif kind == "metal": out[s] = metal(s)
            elif kind == "coingecko": out[s] = cg_price(s)
            elif kind == "hyperliquid": out[s] = str(hl_candles(s, src.get("interval","1h"), src.get("hours",48)))[:400]
            elif kind == "jup":   out[s] = jup_token(s)[:1] if isinstance(jup_token(s), list) else jup_token(s)
        except Exception as e:
            out[s] = f"error: {e}"
        time.sleep(1.0)
    return {"bot": p.get("name"), "data": out}
