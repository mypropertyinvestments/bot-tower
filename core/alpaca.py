"""alpaca.py — Paper-only execution engine.
SAFETY: contains ONLY the paper endpoint. Live endpoint deliberately absent.
mode=research -> order calls raise SafetyError. mode=you-approve -> drafts only.
"""
import json, os, time, urllib.request, urllib.error

PAPER = "https://paper-api.alpaca.markets/v2"
DATA  = "https://data.alpaca.markets/v2"
ENV_CANDIDATES = [os.path.expanduser(p) for p in
                  ("./.env", "~/.env", "~/.hermes/.env")]

class SafetyError(Exception): pass

def _keys():
    for path in ENV_CANDIDATES:
        if os.path.exists(path):
            k = {}
            for line in open(path):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    a, b = line.split("=", 1); k[a.strip()] = b.strip()
            if "ALPACA_KEY_ID" in k:
                return k["ALPACA_KEY_ID"], k["ALPACA_SECRET"]
    raise RuntimeError("ALPACA_KEY_ID not found in env files")

def _req(url, method="GET", body=None):
    kid, sec = _keys()
    req = urllib.request.Request(url, method=method)
    req.add_header("APCA-API-KEY-ID", kid)
    req.add_header("APCA-API-SECRET-KEY", sec)
    data = json.dumps(body).encode() if body is not None else None
    if data: req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "_body": e.read().decode()[:300]}

def check():
    a = _req(f"{PAPER}/account")
    if "_error" in a: return f"account error {a['_error']}"
    return f"paper account {a.get('account_number')} equity ${float(a.get('equity',0)):,.2f}"

# --- reads ---
def account(): return _req(f"{PAPER}/account")
def positions(): return _req(f"{PAPER}/positions")
def orders(status="open"): return _req(f"{PAPER}/orders?status={status}&limit=100")
def quote(sym): return _req(f"{DATA}/stocks/{sym}/quotes/latest")
def bars(sym, tf="1Day", n=5): return _req(f"{DATA}/stocks/{sym}/bars?timeframe={tf}&limit={n}")

# --- order fan-out with mode gate ---
def _gate(mode, action):
    if mode == "research":
        raise SafetyError(f"mode=research forbids {action}")
    if mode == "you-approve":
        os.makedirs("outbox", exist_ok=True)
        return False  # caller writes a draft instead
    return True  # paper

def market_order_notional(sym, side, notional_usd, mode="paper"):
    if not _gate(mode, f"{side} {sym} ${notional_usd}"):
        draft = {"draft": True, "symbol": sym, "side": side, "notional": notional_usd}
        json.dump(draft, open(f"outbox/{int(time.time())}_{sym}_{side}.json", "w"), indent=1)
        return draft
    return _req(f"{PAPER}/orders", "POST", {
        "symbol": sym, "notional": str(notional_usd), "side": side,
        "type": "market", "time_in_force": "day"})

def limit_order(sym, side, qty, limit_price, tif="day", mode="paper"):
    if not _gate(mode, f"limit {side} {sym} {qty}@{limit_price}"):
        return {"draft": True, "symbol": sym, "side": side, "qty": qty, "limit_price": limit_price}
    return _req(f"{PAPER}/orders", "POST", {
        "symbol": sym, "qty": str(qty), "side": side, "type": "limit",
        "limit_price": str(limit_price), "time_in_force": tif})

def cancel_order(oid): return _req(f"{PAPER}/orders/{oid}", "DELETE")
def cancel_all(): return _req(f"{PAPER}/orders", "DELETE")
def close_all(): return _req(f"{PAPER}/positions", "DELETE")

def run(p):
    """Profile actions: snapshot | quote:SYM | buy:SYM:NOTIONAL | sell:SYM:NOTIONAL | flatten"""
    mode = p.get("mode", "research")
    acts = p.get("actions", ["snapshot"])
    out = []
    for a in acts:
        if a == "snapshot":
            acc = account()
            out.append({"equity": acc.get("equity"), "cash": acc.get("cash"),
                        "positions": len(positions() or [])})
        elif a.startswith("quote:"):
            out.append(quote(a.split(":")[1].upper()))
        elif a.startswith("buy:"):
            _, sym, amt = a.split(":")
            out.append(market_order_notional(sym.upper(), "buy", amt, mode))
        elif a.startswith("sell:"):
            _, sym, amt = a.split(":")
            out.append(market_order_notional(sym.upper(), "sell", amt, mode))
        elif a == "flatten":
            out.append({"canceled": str(cancel_all())[:80], "closed": str(close_all())[:80]})
    return {"bot": p.get("name"), "mode": mode, "results": out}
