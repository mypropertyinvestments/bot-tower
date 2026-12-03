#!/usr/bin/env python3
"""Measure whether intraday crypto rules survive realistic costs.

The fleet's live geometry is a 3% stop against a 6% target on a 20-minute loop,
which produced 0 wins in 51 round trips. This asks the prior question: on 1-minute
bars, does ANY fast rule family net a profit after fees?

Costs are the whole argument. Alpaca retail crypto charges a taker fee per side, so
a round trip is modelled at FEE_BPS*2 plus one tick of spread each way. A rule that
only works at zero cost is not a rule.

Usage: python3 audit/hft_study.py [--symbols BTC/USD,SOL/USD] [--tf 1Min]
"""
import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "core"))

import alpaca  # noqa: E402
from detector import rsi  # noqa: E402

FEE_BPS = 0.7           # per side: MEASURED. 33 live fee events over $192,798
                        # gross notional = 1.4 bps per round trip.
SLIP_BPS = 4.0          # per side half-spread: measured BTC 3bps, SOL 7bps
DATA = "https://data.alpaca.markets/v1beta3/crypto/us/bars"
STOCK = "https://data.alpaca.markets/v2/stocks/bars"


def bars(sym, tf="1Min", days=2):
    start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
             ).strftime("%Y-%m-%dT%H:%M:%SZ")
    if "/" in sym:
        r = alpaca._req(f"{DATA}?symbols={sym}&timeframe={tf}&start={start}&limit=10000")
    else:   # US equities need the stock endpoint and a feed
        r = alpaca._req(f"{STOCK}?symbols={sym}&timeframe={tf}&start={start}"
                        f"&limit=10000&feed=iex&adjustment=split")
    if not isinstance(r, dict):
        return []
    out = []
    for b in (r.get("bars") or {}).get(sym, []):
        out.append({"t": b["t"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


def atr(bs, n=14):
    """Average true range in absolute price, so stops scale with the symbol."""
    out = [None] * len(bs)
    for i in range(1, len(bs)):
        tr = max(bs[i]["h"] - bs[i]["l"],
                 abs(bs[i]["h"] - bs[i - 1]["c"]),
                 abs(bs[i]["l"] - bs[i - 1]["c"]))
        if i >= n:
            prev = out[i - 1]
            out[i] = tr if prev is None else (prev * (n - 1) + tr) / n
    return out


def bollinger(closes, n=20, k=2.0):
    out = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        w = closes[i - n + 1:i + 1]
        m = sum(w) / n
        var = sum((x - m) ** 2 for x in w) / n
        sd = var ** 0.5
        out[i] = (m - k * sd, m, m + k * sd)
    return out


def run_symbol(sym, bs, rule, sl_mult=2.0, tp_mult=3.0, max_hold=60,
               fee_bps=None, slip_bps=None):
    """Simulate one rule on one symbol. Long-only (crypto spot has no margin).

    Fills are conservative: entry at the NEXT bar's open after the signal, stop and
    target checked against the bar's high/low, and if a bar could have hit both the
    STOP is assumed first (never the optimistic order).
    """
    closes = [b["c"] for b in bs]
    a = atr(bs)
    r2 = rsi(closes, 2)
    r14 = rsi(closes, 14)
    bb = bollinger(closes)
    trades = []
    i = 30
    while i < len(bs) - 1:
        hit = False
        if rule == "rsi2" and r2[i] is not None and r2[i] < 10:
            hit = True
        elif rule == "rsi14" and r14[i] is not None and r14[i] < 25:
            hit = True
        elif rule == "bb" and bb[i] and closes[i] <= bb[i][0]:
            hit = True
        elif rule == "mom" and i >= 30 and closes[i] > max(closes[i - 30:i]):
            hit = True
        if not hit or not a[i]:
            i += 1
            continue
        entry = bs[i + 1]["o"]
        stop = entry - sl_mult * a[i]
        target = entry + tp_mult * a[i]
        exit_px, j = None, i + 1
        while j < min(i + 1 + max_hold, len(bs)):
            if bs[j]["l"] <= stop:               # stop first: never optimistic
                exit_px = stop
                break
            if bs[j]["h"] >= target:
                exit_px = target
                break
            j += 1
        if exit_px is None:
            j = min(i + max_hold, len(bs) - 1)
            exit_px = bs[j]["c"]
        # express in BPS of entry so BTC at 60k and LINK at 9 are comparable
        gross_bps = (exit_px - entry) / entry * 10000.0
        cost_bps = (FEE_BPS if fee_bps is None else fee_bps) * 2.0 \
            + (SLIP_BPS if slip_bps is None else slip_bps) * 2.0
        trades.append({"sym": sym, "gross": gross_bps,
                       "net": gross_bps - cost_bps,
                       "bars": j - i, "entry": entry})
        i = j + 1
    return trades


def summarize(name, trades):
    if not trades:
        return {"rule": name, "n": 0, "pf": 0.0, "net_bps": 0.0, "win": 0.0,
            "gross_bps": 0.0, "avg_bars": 0}
    net = sum(t["net"] for t in trades) / len(trades)   # avg bps per trade
    win = [t for t in trades if t["net"] > 0]
    loss = [t for t in trades if t["net"] <= 0]
    gp = sum(t["net"] for t in win) or 0.0
    gl = abs(sum(t["net"] for t in loss)) or 1e-9
    return {"rule": name, "n": len(trades),
            "pf": round(gp / gl, 2) if gl else 99.0,
            "net_bps": round(net, 1),
            "gross_bps": round(sum(t["gross"] for t in trades) / len(trades), 1),
            "win": round(100.0 * len(win) / len(trades), 1),
            "avg_bars": round(sum(t["bars"] for t in trades) / len(trades), 1)}


def main():
    global SLIP_BPS
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTC/USD,SOL/USD,ETH/USD,LINK/USD")
    ap.add_argument("--tf", default="1Min")
    ap.add_argument("--slip", type=float, default=SLIP_BPS)
    args = ap.parse_args()
    SLIP_BPS = args.slip

    syms = [s.strip() for s in args.symbols.split(",") if s.strip()]
    data = {s: bars(s, args.tf) for s in syms}
    for s, b in data.items():
        print(f"{s}: {len(b)} bars")

    out = []
    for rule in ("rsi2", "rsi14", "bb", "mom"):
        for sl, tp in ((1.0, 2.0), (2.0, 3.0), (3.0, 6.0)):
            trades = []
            for s in syms:
                trades += run_symbol(s, data[s], rule, sl, tp)
            row = summarize(f"{rule} sl{sl} tp{tp}", trades)
            row["geometry"] = f"{sl}:{tp}"
            out.append(row)
            print(f"  {row['rule']:18s} n={row['n']:4d} pf={row['pf']:5.2f} "
                  f"win={row['win']:5.1f}% gross={row['gross_bps']:6.1f}bps "
                  f"net={row['net_bps']:7.1f}bps "
                  f"hold={row['avg_bars']:4.1f}m")

    out.sort(key=lambda r: (-(r["pf"]), r["n"]))
    print("\nBEST BY PROFIT FACTOR (needs pf > 1.0 net of costs):")
    for r in out[:6]:
        print(f"  {r['rule']:18s} pf={r['pf']:5.2f} n={r['n']:4d} "
              f"net={r['net_bps']:7.1f}bps")
    json.dump(out, open("audit/hft_study.json", "w"), indent=1)


if __name__ == "__main__":
    main()
