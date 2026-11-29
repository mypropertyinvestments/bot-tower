"""detector.py — pattern/indicator signals with fire-once state."""
import os, time

STATE = os.path.expanduser(os.environ.get("TOWER_STATE", "~/.bot-tower/state"))

def seen(tag): return os.path.exists(os.path.join(STATE, f".{tag}"))
def mark(tag):
    os.makedirs(STATE, exist_ok=True)
    open(os.path.join(STATE, f".{tag}"), "w").write(time.strftime("%Y-%m-%d %H:%M"))

def sma(vals, n):
    return [sum(vals[i-n+1:i+1])/n if i >= n-1 else None for i in range(len(vals))]

def rsi(closes, n=14):
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i]-closes[i-1]
        gains.append(max(d,0)); losses.append(max(-d,0))
    out = [None]*n
    for i in range(n, len(closes)):
        g = sum(gains[i-n:i])/n; l = sum(losses[i-n:i])/n
        out.append(100 - 100/(1 + (g/l if l else 1e9)))
    return out

def swing_high(closes, i, k=5):
    w = closes[max(0,i-k):i+k+1]
    return closes[i] == max(w)

def swing_low(closes, i, k=5):
    w = closes[max(0,i-k):i+k+1]
    return closes[i] == min(w)

def check(): return "ok"

def run(p):
    from core import marketdata
    src = p.get("source", {})
    kind = src.get("kind","yahoo")
    if kind == "yahoo":
        closes = marketdata.yahoo_close(src["symbol"], src.get("range","3mo"), src.get("interval","1d"))
    else:
        raise ValueError(f"unsupported detector source kind {kind}")
    rules = p.get("rules", [])
    fired = []
    for r in rules:
        t = r["type"]; tag = f"{p['name']}.{t}"
        hit = False; detail = ""
        px = closes[-1]
        if t == "above":    hit = px > r["level"]; detail = f"{px:.2f} > {r['level']}"
        elif t == "below":  hit = px < r["level"]; detail = f"{px:.2f} < {r['level']}"
        elif t == "rsi_over":
            v = rsi(closes)[-1]; hit = v is not None and v > r["level"]; detail = f"RSI {v:.1f}"
        elif t == "rsi_under":
            v = rsi(closes)[-1]; hit = v is not None and v < r["level"]; detail = f"RSI {v:.1f}"
        elif t == "sma_cross_up":
            f, s = sma(closes, r["fast"]), sma(closes, r["slow"])
            hit = f[-1] and s[-1] and f[-2] and s[-2] and f[-2] <= s[-2] and f[-1] > s[-1]
            detail = f"sma{r['fast']} x sma{r['slow']}"
        if hit and not seen(tag):
            fired.append({"rule": t, "detail": detail}); mark(tag)
    return {"bot": p.get("name"), "price": closes[-1], "fired": fired,
            "message": "; ".join(f"{f['rule']}: {f['detail']}" for f in fired) or "no signal"}
