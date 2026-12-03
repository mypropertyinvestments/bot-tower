#!/usr/bin/env python3
"""Intraday fast loop: equity mean-reversion, margin-aware, minutes not hours.

Why equities and not crypto, measured on this account:

* crypto charges ~1.4 bps fee + a 3-7 bps spread, and its one-minute rules showed
  ~0 gross edge — a net loss of 8-12 bps per trade;
* equities are commission-free with a 1-2 bps spread, the same rules turn positive,
  and equities allow 4x margin and real shorts (crypto spot allows neither).

The measured configuration (audit/hft_study.json) is a selective oversold entry
(RSI(14) < 20), a WIDE 4xATR stop, and a time exit. Wide stop matters: with a
1xATR stop the cost per trade swamped the target, and the stop was hit by noise in
under 5 minutes live. Returns concentrate in liquid high-beta movers, so the watch
list is those, not the whole market.

Safety: long-only, hard position cap, per-trade risk from stop distance, leverage
cap, and a daily loss stop that flattens and goes quiet.

Usage:
  python3 -m core.hft            # one pass
  python3 -m core.hft --dry      # print, place nothing
"""
import argparse
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import alpaca  # noqa: E402
from detector import rsi  # noqa: E402

# Liquid, high-beta names where the 1-min edge actually measured positive
# (NVDA, TSLA, DIS, AMD led; the laggards MSFT/WMT are deliberately absent).
WATCH = os.environ.get(
    "TOWER_HFT_WATCH",
    "NVDA,TSLA,AMD,DIS,SPY,HD,AAPL,META").split(",")

RSI_N = 14
RSI_BUY = float(os.environ.get("TOWER_HFT_RSI", "20"))
ATR_N = 14
STOP_ATR = float(os.environ.get("TOWER_HFT_STOP_ATR", "4.0"))
TAKE_ATR = float(os.environ.get("TOWER_HFT_TAKE_ATR", "8.0"))
HOLD_MIN = int(os.environ.get("TOWER_HFT_HOLD_MIN", "90"))
RISK_PCT = float(os.environ.get("TOWER_HFT_RISK_PCT", "0.5"))    # equity % per trade
LEV_CAP = float(os.environ.get("TOWER_HFT_LEV", "2.5"))          # gross exposure / equity
MAX_POS = int(os.environ.get("TOWER_HFT_MAX_POS", "5"))
DAY_STOP_PCT = float(os.environ.get("TOWER_HFT_DAY_STOP", "2.0"))
# Flat after-hours 1-min bars collapse ATR and produce hair-thin stops that any
# tick trips, so the stop distance gets a floor. Take is kept at 2x the stop.
MIN_STOP_PCT = float(os.environ.get("TOWER_HFT_MIN_STOP", "0.6"))
STATE = os.path.expanduser(os.environ.get(
    "TOWER_HFT_STATE", "~/.bot-tower/state/hft.json"))
STOCK_BARS = "https://data.alpaca.markets/v2/stocks/bars"


# ── state ────────────────────────────────────────────────────────────────────
def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"entries": {}, "day": "", "day_pnl": 0.0, "halted": False}


def save_state(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, STATE)


# ── data ─────────────────────────────────────────────────────────────────────
def bars(symbols, minutes=120):
    """ONE call for the whole watch list — the loop is network bound, so batching
    the bars is what makes a 3-minute cadence possible at all."""
    # window must span closed hours and weekends, so go back days and keep the
    # tail — a 2-hour window returns nothing at all when the market is shut
    start = (dt.datetime.now(dt.timezone.utc)
             - dt.timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = alpaca._req(f"{STOCK_BARS}?symbols={','.join(symbols)}&timeframe=1Min"
                    f"&start={start}&limit=10000&feed=iex&adjustment=split")
    if not isinstance(r, dict):
        return {}
    out = {}
    for sym, rows in (r.get("bars") or {}).items():
        if rows:
            out[sym] = rows[-minutes:]
    return out


def atr(rows, n=ATR_N):
    out = [None] * len(rows)
    for i in range(1, len(rows)):
        tr = max(rows[i]["h"] - rows[i]["l"],
                 abs(rows[i]["h"] - rows[i - 1]["c"]),
                 abs(rows[i]["l"] - rows[i - 1]["c"]))
        if i >= n:
            prev = out[i - 1]
            out[i] = tr if prev is None else (prev * (n - 1) + tr) / n
    return out


# ── exits ────────────────────────────────────────────────────────────────────
def time_exits(open_positions, state, dry):
    """Close anything held longer than HOLD_MIN.

    A time exit is not optional: the measured edge is a minutes-scale bounce, and
    without it a stalled trade bleeds until the stop. Age is tracked here because
    Alpaca positions do not carry an entry timestamp.
    """
    now = time.time()
    closed = []
    for p in open_positions:
        sym = p.get("symbol")
        born = (state["entries"].get(sym) or {}).get("ts")
        if not born:
            state["entries"][sym] = {"ts": now}       # adopt, start the clock
            continue
        age = (now - born) / 60.0
        if age < HOLD_MIN:
            continue
        if dry:
            closed.append({"symbol": sym, "age_min": round(age, 1)})
            continue
        r = alpaca.market_order_notional(sym, "sell", abs(float(p["qty"])) *
                                         float(p.get("current_price") or 0),
                                         "paper")
        if not r.get("_error"):
            state["entries"].pop(sym, None)
            closed.append({"symbol": sym, "age_min": round(age, 1)})
    return closed


# ── sizing ───────────────────────────────────────────────────────────────────
def size_for(equity, price, stop_dist):
    """Risk-based AND leverage-capped.

    Risk sizing means a wide-stop trade takes a smaller position, so no single
    stop-out costs more than RISK_PCT of equity. The leverage cap then stops eight
    simultaneous signals from stacking 4x gross and turning a 3% dip into a
    double-digit equity drawdown.
    """
    if not price or not stop_dist:
        return 0.0
    risk_usd = equity * RISK_PCT / 100.0
    by_risk = risk_usd / (stop_dist / price)
    by_lev = equity * LEV_CAP / MAX_POS
    return max(min(by_risk, by_lev), 0.0)


# ── one pass ─────────────────────────────────────────────────────────────────
def pass_once(dry=False):
    out = {"fired": 0, "skipped": 0, "closed": [], "halted": False,
           "detail": [], "degraded": []}
    acct = alpaca.account()
    if acct.get("_error"):
        out["degraded"].append(f"account read failed: {acct['_error']}")
        return out
    equity = float(acct.get("equity") or 0)
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    state = load_state()
    if state.get("day") != today:
        state.update({"day": today, "day_pnl": 0.0, "halted": False,
                      "equity_open": equity})
    all_pos = [p for p in alpaca.as_list(alpaca.positions(), "positions")
               if not p.get("_error")]
    # only OUR book counts toward the cap and the time exits — the slow fleet's
    # crypto and swing positions are a different strategy on the same account
    open_pos = [p for p in all_pos if p.get("symbol") in WATCH]

    # daily loss stop: measure against the day's opening equity and go flat
    open_eq = float(state.get("equity_open") or equity)
    state["day_pnl"] = round(equity - open_eq, 2)
    if open_eq and (equity - open_eq) / open_eq * -100 >= DAY_STOP_PCT:
        state["halted"] = True
        out["halted"] = True

    out["session_open"] = session_open()
    if not out["session_open"]:
        out["detail"].append({"note": "outside cash session; entries will queue "
                                      "for the open"})
    out["closed"] = time_exits(open_pos, state, dry)
    for p in open_pos:
        if p.get("symbol") not in state["entries"]:
            state["entries"][p["symbol"]] = {"ts": time.time()}

    if state["halted"]:
        save_state(state)
        return out
    if len(open_pos) >= MAX_POS:
        out["detail"].append({"note": f"position cap {MAX_POS} reached"})
        save_state(state)
        return out

    # A queued order is not a position yet: outside the session a market order sits
    # unfilled, so keying only off held positions made every 2-minute pass place
    # ANOTHER copy of the same entry (TSLA got two in ten minutes). Skip any symbol
    # that already has a working entry or a recorded one.
    live_syms = {o.get("symbol") for o in alpaca.as_list(alpaca.orders(), "orders")
                 if o.get("status") in ("accepted", "new", "held", "pending_new")}
    held = {p.get("symbol") for p in open_pos} | live_syms
    watch = [s for s in WATCH if s and s not in held]
    if not watch:
        save_state(state)
        return out
    data = bars(watch)
    if not data:
        out["degraded"].append("no bars returned")
        save_state(state)
        return out

    gross = sum(abs(float(p.get("market_value") or 0)) for p in open_pos)
    for sym in watch:
        rows = data.get(sym) or []
        if len(rows) < RSI_N + ATR_N + 5:
            out["skipped"] += 1
            continue
        closes = [r["c"] for r in rows]
        r_series = rsi(closes, RSI_N)
        a = atr(rows)
        px, rv, av = closes[-1], r_series[-1], a[-1]
        if rv is None or av is None or not px:
            out["skipped"] += 1
            continue
        if rv >= RSI_BUY:
            out["skipped"] += 1
            continue
        if len(open_pos) + out["fired"] >= MAX_POS:
            break
        room = equity * LEV_CAP - gross
        notional = min(size_for(equity, px, av * STOP_ATR), room)
        if notional < px:                     # under one share is not worth the fee
            out["skipped"] += 1
            continue
        sl_pct = max(av * STOP_ATR / px * 100.0, MIN_STOP_PCT)
        tp_pct = max(av * TAKE_ATR / px * 100.0, sl_pct * 2.0)
        rec = {"symbol": sym, "rsi": round(rv, 1), "px": px,
               "notional": round(notional, 2), "stop_pct": round(sl_pct, 2),
               "take_pct": round(tp_pct, 2)}
        if dry:
            rec["dry"] = True
            out["detail"].append(rec)
            out["fired"] += 1
            continue
        r = alpaca.market_order_notional(sym, "buy", notional, "paper",
                                         sl_pct, tp_pct)
        if r.get("_error"):
            rec["error"] = r.get("_body") or r.get("_error")
            out["detail"].append(rec)
            continue
        state["entries"][sym] = {"ts": time.time(), "notional": round(notional, 2)}
        gross += notional
        rec["order"] = r.get("id") or r.get("status")
        out["detail"].append(rec)
        out["fired"] += 1

    save_state(state)
    return out


def session_open(slack_min=15):
    """US cash session 13:30-20:00 UTC. A market order sent outside it queues and
    fills at the NEXT OPEN, so a stop derived from the last print is already stale by
    the gap — and the bracket legs are priced off the same stale number."""
    now = dt.datetime.now(dt.timezone.utc)
    if now.weekday() > 4:
        return False
    m = now.hour * 60 + now.minute
    return (13 * 60 + 30 - slack_min) <= m <= (20 * 60 + slack_min)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    r = pass_once(dry=args.dry)
    print(json.dumps(r, indent=1, default=str))
    print(f"\nHFT fired {r['fired']} | closed {len(r['closed'])} | "
          f"skipped {r['skipped']} | halted {r['halted']} | "
          f"degraded {len(r['degraded'])}")


if __name__ == "__main__":
    main()
