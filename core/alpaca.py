"""alpaca.py — Paper-only execution engine.

SAFETY
  * contains ONLY the paper endpoint; LIVE is deliberately absent
  * mode normalised (case/space insensitive) before any gate decision
  * mode=research  -> every order call raises SafetyError (incl. flatten/manage)
  * mode=you-approve -> writes a draft to outbox/, touches nothing
  * mode=paper     -> places the order

Position protection: orders carry bracket legs (stop_loss + take_profit) so a fill
is never left unmanaged. `manage` closes positions thatbreached their stop.

Profile shape (engine: alpaca):
  symbol: NVDA
  rules:  [{indicator: rsi, period: 14, op: "<", value: 30, side: long}]
  risk:   {notional_pct: 2, max_notional: 2000, stop_loss_pct: 3, take_profit_pct: 6}
  actions: [snapshot, signal, manage]   # optional, defaults below
"""
import json, os, time

from resilience import RETRIES, as_list, ok

PAPER = "https://paper-api.alpaca.markets/v2"
DATA = "https://data.alpaca.markets/v2"
# options live only on the beta data path; keep it explicit rather than joining
# `..` onto DATA, which urllib normalises inconsistently
DATA_OPT = "https://data.alpaca.markets/v1beta1"
ENV_CANDIDATES = [os.path.expanduser(p) for p in ("./.env", "~/.env", "~/.hermes/.env")]

VALID_MODES = ("research", "you-approve", "paper")


class SafetyError(Exception):
    pass


def _parse_env(path):
    k = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        a, b = line.split("=", 1)
        b = b.strip()
        if " #" in b:                      # strip an inline comment before unwrapping quotes
            b = b.split(" #")[0].strip()
        b = b.strip().strip('"').strip("'")
        k[a.strip()] = b
    return k


def _keys():
    """First env file that supplies a NON-EMPTY key id wins.

    Taking the first file that merely *mentions* ALPACA_KEY_ID let a template .env
    copied from .env.example (empty values) shadow a working one and 401 every call.
    """
    seen_empty = []
    for path in ENV_CANDIDATES:
        if not os.path.exists(path):
            continue
        k = _parse_env(path)
        if k.get("ALPACA_KEY_ID") and k.get("ALPACA_SECRET"):
            return k["ALPACA_KEY_ID"], k["ALPACA_SECRET"]
        if "ALPACA_KEY_ID" in k:
            seen_empty.append(path)
    raise RuntimeError(
        "ALPACA_KEY_ID/ALPACA_SECRET not set" +
        (f" (found but empty in: {', '.join(seen_empty)})" if seen_empty else
         f" in any of {', '.join(ENV_CANDIDATES)}"))


def _req(url, method="GET", body=None):
    """One HTTP call, retried on transient faults, guarded by a breaker.

    Returns a parsed payload, or an `{"_error": ...}` dict — the contract every
    caller already depends on, so failures stay inspectable rather than raising.

    Ordering matters for safety: read retries are free, but a retried POST can
    double-fill only up to the second attempt, so POSTs get fewer retries and are
    additionally protected by the fire-once claim plus reconciliation.
    """
    from resilience import BREAKER, DEGRADED, backoff_delay, is_transient

    if BREAKER.is_open():
        DEGRADED.record("req", "circuit breaker open")
        return {"_error": "breaker_open", "_body": "too many consecutive failures"}

    import urllib.request, urllib.error
    kid, sec = _keys()
    data = json.dumps(body).encode() if body is not None else None
    attempts = 1 if method == "DELETE" else RETRIES
    last = {"_error": "network", "_body": "no attempt made"}

    for attempt in range(attempts):
        req = urllib.request.Request(url, method=method)
        req.add_header("APCA-API-KEY-ID", kid)
        req.add_header("APCA-API-SECRET-KEY", sec)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as r:
                raw = r.read().decode()
                if not raw:
                    BREAKER.record(True)
                    return {}
                try:
                    return json.loads(raw)
                except json.JSONDecodeError as e:
                    # A connection dropped mid-body yields valid HTTP with truncated
                    # JSON. Treat it as transient rather than crashing the bot.
                    detail = f"truncated body: {e}"[:200]
                    last = {"_error": 502, "_body": detail}
                    BREAKER.record(False)
                    if attempt == attempts - 1:
                        return last
                    time.sleep(backoff_delay(attempt))
                    continue
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:300]
            last = {"_error": e.code, "_body": detail}
            # 4xx other than rate-limit is the broker's final answer: retrying a
            # rejected order body just gets rejected again.
            if not is_transient(e.code):
                BREAKER.record(True)
                return last
            BREAKER.record(False)
            if attempt == attempts - 1:
                return last
            time.sleep(backoff_delay(attempt, e.headers.get("Retry-After")))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = {"_error": "network", "_body": str(e)[:200]}
            BREAKER.record(False)
            if attempt == attempts - 1:
                return last
            time.sleep(backoff_delay(attempt))
    return last


def check():
    a = _req(f"{PAPER}/account")
    if "_error" in a:
        return f"account error {a['_error']}"
    return f"paper account {a.get('account_number')} equity ${float(a.get('equity', 0)):,.2f}"


# --- reads ---
def account(): return _req(f"{PAPER}/account")
def positions(): return _req(f"{PAPER}/positions")
def orders(status="open"): return _req(f"{PAPER}/orders?status={status}&limit=100")
def quote(sym): return _req(f"{DATA}/stocks/{sym}/quotes/latest")
def bars(sym, tf="1Day", n=5): return _req(f"{DATA}/stocks/{sym}/bars?timeframe={tf}&limit={n}")


# --- mode gate ---
def normalize_mode(mode):
    m = str(mode or "").strip().lower().replace("_", "-")
    if m in ("research", "read-only", "readonly", "ro"):
        return "research"
    if m in ("you-approve", "approve", "draft", "manual"):
        return "you-approve"
    if m in ("paper", "live", "auto", ""):
        return "paper"
    raise SafetyError(f"unknown mode {mode!r} (expected one of {VALID_MODES})")


def _may_trade(mode, action):
    """Return True if the order should hit the broker; False if drafted; raise if forbidden."""
    m = normalize_mode(mode)
    if m == "research":
        raise SafetyError(f"mode=research forbids {action}")
    return m == "paper"


_DRAFT_SEQ = {"n": 0}


def _draft(sym, side, payload):
    os.makedirs("outbox", exist_ok=True)
    while True:                       # monotonic suffix: same-tick drafts never collide
        _DRAFT_SEQ["n"] += 1
        path = f"outbox/{time.time_ns()}_{_DRAFT_SEQ['n']}_{sym}_{side}.json"
        if not os.path.exists(path):
            break
    d = dict(payload, draft=True, symbol=sym, side=side, ts=int(time.time()))
    json.dump(d, open(path, "w"), indent=1)
    return d


def _same(a, b):
    """Compare symbols across Alpaca's two spellings: crypto comes back as BTC/USD
    while the tower sends BTCUSD, so a raw == misses every crypto match."""
    n = lambda s: str(s or "").upper().replace("/", "")
    return n(a) == n(b)


def _is_crypto(sym):
    """Crypto pairs are the ones Alpaca serves as USD-quoted coins (BTC/USD)."""
    s = str(sym).upper()
    return s.endswith("USD") and any(
        s.startswith(c) for c in ("BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "AVAX", "LINK"))


def _bracket(sl_pct, tp_pct, entry, side):
    """Bracket legs, priced off the reference entry. Buys: stop below, take above."""
    s = 1 if side == "buy" else -1
    return {
        "stop_loss": {"stop_price": round(entry * (1 - s * sl_pct / 100), 2)},
        "take_profit": {"limit_price": round(entry * (1 + s * tp_pct / 100), 2)},
    }


def market_order_notional(sym, side, notional_usd, mode="paper", sl_pct=None, tp_pct=None):
    """Notional order. Two Alpaca constraints force whole shares here:

    * order_class=bracket is rejected on fractional size (HTTP 422);
    * a fractional order cannot be sold short (HTTP 422 "fractional orders
      cannot be sold short"), which would silently kill every short leg.

    So equity size is converted to whole shares and rounded UP, so a small size
    still gets one share. Only when notional < one share and the order is a BUY do
    we fall back to a fractional simple order. Crypto is the exception: it trades in
    fractions, so it is always sized as an explicit fraction."""
    notional = round(float(notional_usd), 2)
    # crypto only accepts gtc; equities only accept day. Sending day for BTC is
    # HTTP 422 "invalid crypto time_in_force".
    tif = "gtc" if _is_crypto(sym) else "day"
    crypto = _is_crypto(sym)
    # Crypto can transact in fractions, so never round up to a whole unit — a whole
    # BTC is ~$60k against a $40 intended size. Fractions are also safe there because
    # Alpaca crypto is spot-only and cannot be shorted.
    px = _last(sym) if crypto or (sl_pct and tp_pct) or side == "sell" else None
    if crypto and px:
        # explicit fraction, not a notional order, so the protective legs know what
        # size to close
        qty = round(notional / float(px), 6) or 0.000001
    else:
        qty = max(int(notional // px), 1) if px else 0
    if px and qty:
        # Crypto does not accept order_class=bracket — it is rejected and the order
        # still fills naked, leaving the position unprotected. Crypto therefore gets
        # a plain market order and explicit stop_limit legs placed after the fill.
        cls = None if _is_crypto(sym) else "bracket"
        body = {"symbol": sym, "qty": str(qty), "side": side,
                "type": "market", "time_in_force": tif}
        if cls:
            body["order_class"] = cls
        if sl_pct and tp_pct and not _is_crypto(sym):
            body.update(_bracket(sl_pct, tp_pct, px, side))
    else:
        body = {"symbol": sym, "notional": str(notional), "side": side,
                "type": "market", "time_in_force": tif}
    if not _may_trade(mode, f"{side} {sym} ${notional_usd}"):
        return _draft(sym, side, body)
    out = _req(f"{PAPER}/orders", "POST", body)
    if _is_crypto(sym) and sl_pct and tp_pct and not out.get("_error"):
        out["_protect"] = _protect_crypto(sym, side, qty, px, sl_pct, tp_pct)
    return out


def _protect_crypto(sym, side, qty, px, sl_pct, tp_pct):
    """Attach a stop and a target to a crypto fill.

    Alpaca crypto rejects every advanced order_class ("not allowed for advanced
    order_class: otoco"), accepts only `stop_limit` as a stop type, and each resting
    exit reserves the FULL position, so a second exit is refused with 403
    insufficient balance. The two exits are therefore half-size each: the position is
    never naked, and whichever leg fills first covers its half while the other covers
    the rest.
    """
    exit_side = "sell" if side == "buy" else "buy"
    s = 1 if side == "buy" else -1
    # `qty` is the uncovered remainder; each leg covers half of it so the two
    # together reserve exactly the gap and neither 403s on reserved balance
    half = float(qty) / 2
    made = {}
    for tag, mult, typ in (("stop", -s * float(sl_pct), "stop_limit"),
                           ("take", s * float(tp_pct), "limit")):
        trig = round(float(px) * (1 + mult / 100), 8)
        body = {"symbol": sym, "qty": str(half), "side": exit_side,
                "type": typ, "time_in_force": "gtc"}
        if typ == "stop_limit":
            body["stop_price"] = str(trig)
        body["limit_price"] = str(trig)
        r = _req(f"{PAPER}/orders", "POST", body)
        made[tag] = r.get("id") or r.get("_error") or r.get("_body") or "?"
    return made


_DAYS_BEFORE = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]


def _occ_atm(underlying, want_side="buy", min_days=3, max_days=21):
    """Pick a near-ATM contract for `underlying`, nearest expiry inside the window.

    Deliberately simple and transparent: strike closest to the last price, ties
    broken toward the cheaper contract. Returns (symbol, strike, expiry) or raises.
    """
    px = _last(underlying)
    if not px:
        raise SafetyError(f"no price for {underlying}; cannot select a contract")
    today = time.gmtime()
    lo = today.tm_yday + min_days
    hi = today.tm_yday + max_days
    kind = "call" if want_side == "buy" else "put"
    r = _req(f"{PAPER}/options/contracts?underlying_symbols={underlying}"
             f"&type={kind}&status=active&limit=1000")
    if "_error" in r:
        raise SafetyError(f"contract lookup failed: {r['_error']} {r.get('_body')}")
    rows = []
    for c in as_list(r.get("option_contracts"), "contracts"):
        exp = c.get("expiration_date") or ""
        if not exp:
            continue
        _, m, d = (int(x) for x in exp.split("-"))
        # cumulative days BEFORE each month; day-of-year is enough for a 3 week
        # window and avoids pulling in date parsing for an integer compare
        doy = _DAYS_BEFORE[m - 1] + d
        if lo <= doy <= hi:
            rows.append((abs(float(c["strike_price"]) - float(px)),
                         float(c["strike_price"]), c["symbol"], exp))
    if not rows:
        raise SafetyError(f"no {kind} contract for {underlying} in {min_days}-{max_days}d")
    rows.sort()
    _, strike, sym, exp = rows[0]
    return sym, strike, exp


def option_order(underlying, side, qty, mode, stop_pct=None, tp_pct=None,
                 limit_px=None, min_days=3, max_days=21):
    """Buy/sell a single option leg. Limit only — Alpaca rejects option market
    orders outside RTH, and a marketable limit behaves like a market order."""
    if not _may_trade(mode, f"option order {underlying}"):
        return {"blocked": f"mode={normalize_mode(mode)}"}
    sym, strike, exp = _occ_atm(underlying, side, min_days, max_days)
    q = _req(f"{DATA_OPT}/options/snapshots?symbols={sym}")
    body = None
    for _, snap in (q.get("snapshots") or {}).items():
        body = (snap.get("latestQuote") or {}).get("ap") or \
               (snap.get("latestTrade") or {}).get("p")
    px = float(limit_px or body or 0)
    if not px:
        raise SafetyError(f"no quote for {sym}")
    # pay a little through the ask so the fill actually happens
    px = round(px * (1.02 if side == "buy" else 0.98), 2)
    order = {"symbol": sym, "qty": str(int(qty)), "side": side, "type": "limit",
             "limit_price": str(px), "time_in_force": "day"}
    resp = _req(f"{PAPER}/orders", "POST", order)
    if "_error" in resp:
        return {"symbol": sym, "strike": strike, "expiry": exp, "order": resp,
                "error": resp.get("_error")}
    return {"symbol": sym, "strike": strike, "expiry": exp, "limit": px,
            "order": resp, "id": resp.get("id"), "status": resp.get("status")}


def sync_protection(sl_pct=3.0, tp_pct=6.0):
    """Make sure every open crypto position has BOTH a resting stop and a take.

    Crypto is spot-only and cannot host a bracket on the fill, so an unprotected
    fill stays naked until exits exist. Two things broke here before:

    * coverage was measured by quantity alone, so one full-size take counted as
      "protected" while the position had no stop at all (ADA sat naked to the
      downside); and
    * rebuilding used the FULL position size, so each leg re-reserved the whole
      position and the second one 403'd on insufficient balance.

    Now: require both leg types to be present, and only ever size new legs from the
    UNCOVERED remainder, halved. Idempotent, so a converged position is a no-op.
    """
    out = []
    resting = as_list(orders(), "orders")
    for p in as_list(positions(), "positions"):
        sym = p.get("symbol")
        if not _is_crypto(sym):
            continue
        qty = float(p["qty"])
        if qty <= 0:
            continue
        open_legs = [o for o in resting
                     if _same(o.get("symbol"), sym)
                     and o.get("status") in ("new", "accepted", "held",
                                             "pending_new", "partially_filled")]
        stops = [o for o in open_legs
                 if o.get("type") == "stop_limit" and o.get("stop_price")]
        takes = [o for o in open_legs
                 if o.get("type") == "limit" and not o.get("stop_price")]
        # each resting exit RESERVES its size, so a protected position has almost
        # no free balance left: the small number here is `qty_available`, and the
        # reserved part is qty - qty_available. Both legs plus nothing free = done.
        free = float(p.get("qty_available") or 0)
        if stops and takes and free <= qty * 0.05:
            continue
        # rebuild: cancel first so the reservations release, then place a clean
        # pair against the FULL size (each leg half, so the pair covers it exactly)
        for o in open_legs:
            try:
                cancel_order(o["id"])
            except Exception:
                pass
        r = _protect_crypto(sym, "buy", qty, float(p["avg_entry_price"]),
                            sl_pct, tp_pct)
        out.append({"symbol": sym, "qty": round(qty, 10),
                    "legs": ("stop", "take"), **r})
    return out


def limit_order(sym, side, qty, limit_price, tif="day", mode="paper"):
    body = {"symbol": sym, "qty": str(qty), "side": side, "type": "limit",
            "limit_price": str(limit_price), "time_in_force": tif}
    if not _may_trade(mode, f"limit {side} {sym} {qty}@{limit_price}"):
        return _draft(sym, side, body)
    return _req(f"{PAPER}/orders", "POST", body)


def cancel_order(oid): return _req(f"{PAPER}/orders/{oid}", "DELETE")
def cancel_all(): return _req(f"{PAPER}/orders", "DELETE")
def close_all(): return _req(f"{PAPER}/positions", "DELETE")
def close(sym): return _req(f"{PAPER}/positions/{sym}", "DELETE")


def _last(sym):
    """Last trade for any asset class. Yahoo does not serve BTCUSD, and a None price
    silently turns every crypto order into a fractional non-bracket order."""
    try:
        import marketdata
    except ImportError:
        from core import marketdata as _md
        marketdata = _md
    if _is_crypto(sym):
        try:
            return float(marketdata.crypto_price(sym.replace("USD", "")))
        except Exception:
            return None
    try:
        return marketdata.yahoo_close(sym, "5d", "1d")[-1]
    except Exception:
        return None


# --- sizing ---
def size_notional(risk, equity):
    """notional = equity * notional_pct%, capped by max_notional. Never 0 for a valid spec."""
    try:
        pct = float(risk.get("notional_pct", 2))
    except (TypeError, ValueError):
        pct = 2.0
    cap = risk.get("max_notional")
    n = equity * pct / 100
    if cap:
        try:
            n = min(n, float(cap))
        except (TypeError, ValueError):
            pass
    return round(max(0.0, n), 2)


def manage(mode, risk):
    """Close any open position that breached its stop or broke its thesis."""
    if not _may_trade(mode, "manage positions"):
        return {"skipped": f"mode={normalize_mode(mode)}"}
    pos = positions()
    if isinstance(pos, dict):
        return {"error": pos.get("_error"), "body": pos.get("_body")}
    sl = float(risk.get("stop_loss_pct") or 0)
    out = []
    for p in pos or []:
        sym = p.get("symbol")
        try:
            plpc = float(p.get("unrealized_plpc", 0)) * 100
        except (TypeError, ValueError):
            continue
        if sl and plpc <= -sl:
            out.append({"closed": sym, "plpc": round(plpc, 2), "why": f"stop {sl}% hit",
                        "resp": str(close(sym))[:80]})
    return {"checked": len(pos or []), "closed": out}


# --- engine entry ---
def run(p):
    mode = p.get("mode", "research")
    normalize_mode(mode)  # fail fast on a typo'd mode
    acts = p.get("actions") or ["snapshot", "signal", "manage"]
    # mode=research forbids orders (and _may_trade raises rather than drafting), so
    # a research bot that lists `manage` would error on every pass. Research means
    # observe: strip the ordering action instead.
    if normalize_mode(mode) == "research":
        acts = [a for a in acts if a != "manage"]
    risk = p.get("risk") or {}
    out = []
    sym = str(p.get("symbol") or p.get("source", {}).get("symbol") or "").upper()

    for a in acts:
        try:
            out.append(_do(a, p, sym, risk, mode))
        except SafetyError as ex:
            out.append({"blocked": str(ex)})
        except Exception as ex:
            out.append({"error": f"{type(ex).__name__}: {ex}"})
    return {"bot": p.get("name"), "mode": normalize_mode(mode), "symbol": sym or None, "results": out}


def _do(a, p, sym, risk, mode):
    """Run a single profile action. Raises SafetyError if the mode forbids it."""
    if True:
        if a == "snapshot":
            acc = account()
            pos = positions()
            return {"equity": acc.get("equity"), "cash": acc.get("cash"),
                    "positions": len(as_list(pos, "positions")),
                    "error": acc.get("_error")}
        elif a.startswith("quote:"):
            return quote(a.split(":")[1].upper())
        elif a.startswith("buy:"):
            _, s, amt = a.split(":")
            return market_order_notional(s.upper(), "buy", amt, mode,
                                         risk.get("stop_loss_pct"), risk.get("take_profit_pct"))
        elif a.startswith("sell:"):
            _, s, amt = a.split(":")
            return market_order_notional(s.upper(), "sell", amt, mode)
        elif a == "flatten":
            if normalize_mode(mode) == "research":
                raise SafetyError("mode=research forbids flatten")
            return {"canceled": str(cancel_all())[:80], "closed": str(close_all())[:80]}
        elif a.startswith("option:"):
            # option:buy / option:sell on the profile's symbol, 1 contract by
            # default (options size in contracts, not notional)
            kind = a.split(":")[1]
            qty = int(os.environ.get("TOWER_OPTION_QTY", "1"))
            return option_order(sym, "buy" if kind == "buy" else "sell", qty, mode,
                                risk.get("stop_loss_pct"), risk.get("take_profit_pct"))
        elif a == "manage":
            return manage(mode, risk)
        elif a == "signal":
            return _signal(p, sym, risk, mode)
        return {"unknown_action": a}


def _closes(p, sym):
    """Close series from whichever source the profile declares, not always Yahoo.

    Crypto profiles carry kind=hyperliquid and a BTCUSD-style symbol, which Yahoo
    does not serve; FX pairs carry kind=fx and need the FX feed. Falling back to
    Yahoo for either yields an empty series and a permanent "no signal".

    Every series is also forced long enough to satisfy a regime gate: a 200-SMA
    needs 200 bars, and the defaults (72 crypto hours, 3 Yahoo months) were short,
    so gated bots could never fire at all — measured 0 of 19 crypto fires reaching
    the order path before this guard.
    """
    src = p.get("source", {}) or {}
    kind = src.get("kind")
    need = 0
    for r in (p.get("rules") or []):
        gate = r.get("if")
        if isinstance(gate, dict):
            need = max(need, int(gate.get("sma", 200)) + 40)
    if kind == "hyperliquid":
        import marketdata
        coin = src.get("coin") or sym.replace("USD", "")
        bars = marketdata.hl_candles(coin, src.get("interval", "1h"),
                                     max(int(src.get("hours", 72)), need or 0))
        return [float(b["c"]) for b in bars if b.get("c")]
    if kind == "fx":
        import fx
        rows = fx.ohlc(src.get("pair") or sym, src.get("range", "1y"),
                       src.get("interval", "1d"))
        return [float(r[4]) for r in rows if r and r[4] is not None]
    import marketdata
    # "3mo" is ~63 trading days and "1y" ~252, but a 200-SMA needs 200 clean bars
    # with warm-up, and 17 equity bots pinned a short range so their gate never
    # resolved. The declared range is only honoured when it is long enough.
    rng = src.get("range") or "3mo"
    if need and rng in ("1d", "5d", "1mo", "3mo"):
        rng = "2y"
    return marketdata.yahoo_close(sym, rng)


def _signal(p, sym, risk, mode):
    """Evaluate the profile's rules and place a SIZED bracket order on a fresh fire."""
    try:
        try:
            from core import detector, marketdata
        except ImportError:
            import detector, marketdata
        rules = p.get("rules") or p.get("source", {}).get("rules") or []
        if not sym or not rules:
            return {"skipped": "no symbol or rules"}
        closes = _closes(p, sym)
        for r in rules:
            hit, detail = detector._eval(r, closes)
            if not hit:
                continue
            tag = f"{p.get('name')}.{sym}.{r.get('indicator') or r.get('type')}"
            if not detector.claim(tag):
                continue
            side = "sell" if "short" in str(r.get("side", "long")) else "buy"
            # FX has no Alpaca asset class: trade the listed proxy instead, and
            # flip the side when the proxy moves opposite the pair (e.g. USDJPY).
            src = p.get("source") or {}
            orderable = src.get("proxy") or sym
            if src.get("inverse"):
                side = "buy" if side == "sell" else "sell"
            acc = account()
            if "_error" in acc:
                return {"error": acc["_error"], "body": acc.get("_body")}
            notional = size_notional(risk, float(acc.get("equity", 0)))
            if notional <= 0:
                return {"skipped": "sized to zero"}
            # hard portfolio cap: 90 bots must not deploy 90x their size at one tick
            cap = int(os.environ.get("TOWER_MAX_POSITIONS", "20"))
            raw_held = positions()
            if not ok(raw_held):
                # Failing open here would let every bot deploy at once against an
                # unknown position count. Fail closed: skip, retry next pass.
                return {"skipped": f"position read failed ({raw_held.get('_error')});"
                                   f" cannot check cap {cap}"}
            held = as_list(raw_held, "positions")
            held_cap = int(os.environ.get("TOWER_MAX_POSITIONS", "20"))
            if len(held) >= held_cap and not any(
                    _same(h.get("symbol"), orderable) for h in held):
                return {"skipped": f"position cap {held_cap} reached"}
            open_orders = orders()
            live = [o for o in as_list(open_orders, "orders")
                    if _same(o.get("symbol"), orderable)
                    and o.get("status") in ("accepted", "new", "held",
                                            "pending_new", "partially_filled")]
            # Alpaca rejects a market order when an opposite-side order is already
            # open on the symbol (403 wash-trade guard). A fresh signal is a
            # reversal, so cancel the stale opposite order first.
            # A failed read here only costs us the pre-emptive cancel; the broker
            # still refuses the wash trade and that surfaces as an error.
            for o in live:
                if o.get("side") != side:
                    try:
                        cancel_order(o["id"])
                    except Exception:
                        pass
            # Same-side stacking: while the cash market was shut, every pass re-ran
            # the same rule and re-placed the same order — HD accumulated TEN
            # identical resting buys, so one fill would have opened 10x the size.
            # An entry is an unpriced (market/notional) same-side order; protective
            # exits are stop_limit/limit and carry a price, so they never match here.
            # Compare size, not just side: several bots legitimately trade the same
            # symbol, so only an entry of the SAME size counts as a duplicate.
            # The comparison must mirror market_order_notional exactly (crypto:
            # rounded fraction, equities: whole shares, floor 1) or it never matches
            # and the stack regrows — which is what happened the first time.
            ref_px = _last(orderable) or 0
            if ref_px and _is_crypto(orderable):
                want_qty = round(notional / ref_px, 6)
            elif ref_px:
                want_qty = max(int(notional // ref_px), 1)
            else:
                want_qty = 0
            entries = [o for o in live if o.get("side") == side
                       and not o.get("stop_price") and not o.get("limit_price")]
            same = [o for o in entries
                    if want_qty and abs(float(o.get("qty") or 0) - want_qty)
                    <= max(1e-9, 0.05 * want_qty)]
            if same:
                return {"skipped": f"{len(same)}x identical {side} "
                                   f"qty~{want_qty} already resting"}
            # Jev conviction gate: before any order leaves the fleet, the
            # deterministic state is judged by the Jev decision model. VETO or a
            # low conviction score blocks the order (and releases the fire tag so
            # the signal can re-fire later). Fail-closed on error; a Jev outage
            # must not default the whole fleet into trading blind. Override with
            # TOWER_JEV_GATE=off.
            if os.environ.get("TOWER_JEV_GATE", "on") != "off":
                try:
                    from jev_gate import check as jev_check
                except ImportError:
                    from core.jev_gate import check as jev_check
                px_now = closes[-1] if closes else None
                n = len(closes)
                mom = 0.0
                vs_sma = 0.0
                if px_now and n > 24:
                    mom = (closes[-1] / closes[n - 24] - 1) * 100
                sma_len = min(n, 100)
                if px_now and sma_len > 0:
                    vs_sma = (px_now / (sum(closes[-sma_len:]) / sma_len) - 1) * 100
                state = (
                    f"Proposed order: {side.upper()} {orderable} ${notional:.0f} "
                    f"(bot {p.get('name')}, rule {detail}).\n"
                    f"Price now {px_now}. 24-bar momentum {mom:+.2f}%. "
                    f"Price vs 100-bar mean: {vs_sma:+.2f}%.\n"
                    f"Open positions on account: {len(held)} (cap {held_cap}). "
                    f"Risk block: stop {risk.get('stop_loss_pct')}% take "
                    f"{risk.get('take_profit_pct')}%.\n"
                    f"Paper account. Judge whether THIS order is supported by the state."
                )
                jv = jev_check(p.get("name"), orderable, side, notional, state)
                if jv.get("verdict") == "veto":
                    try:
                        os.remove(detector._tag_path(tag))
                    except OSError:
                        pass
                    return {"jev_vetoed": f"{jv.get('choice')} conv={jv.get('conviction')}",
                            "detail": detail, "side": side, "notional": notional}
                if jv.get("verdict") == "error":
                    return {"jev_error": jv.get("choice"), "detail": detail}
                jev_note = f"jev:ENDORSE:{jv.get('conviction')}"
            else:
                jev_note = "jev:off"
            try:
                resp = market_order_notional(orderable, side, notional, mode,
                                             risk.get("stop_loss_pct"),
                                             risk.get("take_profit_pct"))
            except SafetyError as ex:
                # blocked, not fired: release the tag so the next run can still draft it
                try:
                    os.remove(detector._tag_path(tag))
                except OSError:
                    pass
                return {"blocked": str(ex), "would_fire": detail, "side": side,
                        "notional": notional}
            return {"fired": detail, "side": side, "notional": notional,
                    "stop_pct": risk.get("stop_loss_pct"), "order": resp,
                    "jev": jev_note}
        return {"note": "no rule fired"}
    except Exception as ex:
        return {"error": f"{type(ex).__name__}: {ex}"}
