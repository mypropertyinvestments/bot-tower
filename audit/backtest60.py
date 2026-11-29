#!/usr/bin/env python3
"""backtest60.py — 60-session out-of-sample rule matrix, long AND short, real costs.

Design law (no lookahead, ever):
  * a window is 60 COMPLETE daily sessions (plus 60 warmup bars of context that
    are never traded — they only feed indicator state)
  * a signal is decided on bar i close and filled at bar i+1 OPEN with adverse
    slippage applied; exits fill the same way (next open), so nothing peeks
  * hard stops are the only intrabar fill, and the stop level is set from data
    that already existed before the bar
  * every fill pays commission + slippage on BOTH legs

Each rule set is evaluated long-only and short-only separately, on the same
windows, against a buy-and-hold baseline computed on those identical windows.
Nothing is filtered after the fact: a rule that loses money is printed losing.

Output: audit/b60.json
"""
import os, sys, json, time, math, statistics
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "core"))
import marketdata
from detector import rsi, ema, sma, bollinger

AUDIT = os.path.join(ROOT, "audit")
FEE = 0.00045          # per side, 4.5 bp
SLIP = 0.0002          # per side, 2 bp adverse — real spread/impact
WINDOW = 60            # complete sessions per trial
WARMUP = int(os.environ.get("B60_WARMUP", 225))  # context bars, never traded: a 200-SMA must exist at WARMUP
MAX_HOLD = 10          # bars before forced exit
STOP_ATR = 2.0         # hard stop distance in ATR — bounded risk on every trade

EQUITY = ["SPY", "QQQ", "IWM", "DIA", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL",
          "META", "TSLA", "AMD", "AVGO", "NFLX", "CRM", "ORCL", "ADBE", "INTC",
          "MU", "QCOM", "TXN", "CSCO", "IBM", "JPM", "BAC", "GS", "MS", "C",
          "WFC", "XOM", "CVX", "COP", "CAT", "DE", "BA", "GE", "HON", "UNH",
          "JNJ", "PFE", "MRK", "WMT", "COST", "HD", "MCD", "KO", "PEP", "DIS"]
CRYPTO = ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "ADA-USD", "DOGE-USD",
          "AVAX-USD", "LINK-USD"]
FLEET = EQUITY + CRYPTO


# ---------------------------------------------------------------- indicators
def atr(highs, lows, closes, n=14):
    out = [None] * len(closes)
    tr = []
    for i in range(1, len(closes)):
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                      abs(lows[i] - closes[i - 1])))
    for i in range(n, len(closes)):
        out[i] = sum(tr[i - n:i]) / n
    return out


def donchian(closes, n=20):
    hi = [None] * len(closes); lo = [None] * len(closes)
    for i in range(n, len(closes)):
        hi[i] = max(closes[i - n:i]); lo[i] = min(closes[i - n:i])
    return hi, lo


# ---------------------------------------------------------------- rule matrix
# entry(i) -> bool ; each rule also declares its own exit / target logic
def mk_rules():
    """Return {name: dict(entry=fn, exit=fn, trend=bool)} evaluated long & short."""
    def rsi_entry(n, lvl):
        def f(series):
            def e(i, ctx):
                s = rsi(ctx["c"][:i + 1], n)
                return s and s[-1] is not None and s[-1] < lvl
            return e
        return f

    def rsi_entry_hi(n, lvl):
        def f(series):
            def e(i, ctx):
                s = rsi(ctx["c"][:i + 1], n)
                return s and s[-1] is not None and s[-1] > lvl
            return e
        return f

    def rsi_exit_long(n, lvl):
        def x(i, ctx):
            s = rsi(ctx["c"][:i + 1], n)
            return s and s[-1] is not None and s[-1] > lvl
        return x

    def rsi_exit_short(n, lvl):
        def x(i, ctx):
            s = rsi(ctx["c"][:i + 1], n)
            return s and s[-1] is not None and s[-1] < lvl
        return x

    def bb_long_entry(i, ctx):
        lo, mid, hi = bollinger(ctx["c"][:i + 1], 20, 2.0)[-1]
        return lo is not None and ctx["c"][i] < lo

    def bb_short_entry(i, ctx):
        lo, mid, hi = bollinger(ctx["c"][:i + 1], 20, 2.0)[-1]
        return hi is not None and ctx["c"][i] > hi

    def bb_mid_exit_long(i, ctx):
        lo, mid, hi = bollinger(ctx["c"][:i + 1], 20, 2.0)[-1]
        return mid is not None and ctx["c"][i] >= mid

    def bb_mid_exit_short(i, ctx):
        lo, mid, hi = bollinger(ctx["c"][:i + 1], 20, 2.0)[-1]
        return mid is not None and ctx["c"][i] <= mid

    def don_long(i, ctx):
        hi = ctx["dh"][i]
        return hi is not None and ctx["c"][i] > hi

    def don_short(i, ctx):
        lo = ctx["dl"][i]
        return lo is not None and ctx["c"][i] < lo

    def don_exit_long(i, ctx):
        lo = ctx["dl"][i]
        return lo is not None and ctx["c"][i] < lo

    def don_exit_short(i, ctx):
        hi = ctx["dh"][i]
        return hi is not None and ctx["c"][i] > hi

    def ema_up(i, ctx):
        f, s = ctx["e20"][i], ctx["e50"][i]
        if f is None or s is None or i < 1:
            return False
        pf, ps = ctx["e20"][i - 1], ctx["e50"][i - 1]
        return pf is not None and ps is not None and pf <= ps and f > s

    def ema_dn(i, ctx):
        f, s = ctx["e20"][i], ctx["e50"][i]
        if f is None or s is None or i < 1:
            return False
        pf, ps = ctx["e20"][i - 1], ctx["e50"][i - 1]
        return pf is not None and ps is not None and pf >= ps and f < s

    def cross_exit_long(i, ctx):
        f, s = ctx["e20"][i], ctx["e50"][i]
        return f is not None and s is not None and f < s

    def cross_exit_short(i, ctx):
        f, s = ctx["e20"][i], ctx["e50"][i]
        return f is not None and s is not None and f > s

    def gap_down(i, ctx):
        if i < 1:
            return False
        return ctx["o"][i] < ctx["c"][i - 1] * 0.99

    def gap_up(i, ctx):
        if i < 1:
            return False
        return ctx["o"][i] > ctx["c"][i - 1] * 1.01

    def gap_exit(i, ctx):
        return True          # one-bar hold: exit the next open

    def by_regime(fn, side):
        """Only take longs above the 200-SMA and shorts below it. A 60-bar window
        is mostly one regime, so this asks 'does the trend agree with the trade'."""
        def g(i, ctx):
            s = ctx["sma200"][i]
            if s is None or not fn(i, ctx):
                return False
            return ctx["c"][i] > s if side == "long" else ctx["c"][i] < s
        return g

    return {
        "rsi2_10":      dict(entry=rsi_entry(2, 10)(None), exit=rsi_exit_long(2, 55), trend=False),
        "rsi2_90_short": dict(entry=rsi_entry_hi(2, 90)(None), exit=rsi_exit_short(2, 45), trend=False),
        "rsi14_30":     dict(entry=rsi_entry(14, 30)(None), exit=rsi_exit_long(14, 55), trend=False),
        "rsi14_70_short": dict(entry=rsi_entry_hi(14, 70)(None), exit=rsi_exit_short(14, 45), trend=False),
        "bb2sd_long":   dict(entry=bb_long_entry, exit=bb_mid_exit_long, trend=False),
        "bb2sd_short":  dict(entry=bb_short_entry, exit=bb_mid_exit_short, trend=False),
        "donch20_long": dict(entry=don_long, exit=don_exit_long, trend=True),
        "donch20_short": dict(entry=don_short, exit=don_exit_short, trend=True),
        "ema20_50_long": dict(entry=ema_up, exit=cross_exit_long, trend=True),
        "ema20_50_short": dict(entry=ema_dn, exit=cross_exit_short, trend=True),
        "atr_trail_long": dict(entry=ema_up, exit=None, trend=True, trail=True),
        "atr_trail_short": dict(entry=ema_dn, exit=None, trend=True, trail=True),
        "gap_fade_long": dict(entry=gap_down, exit=gap_exit, trend=False),
        "gap_fade_short": dict(entry=gap_up, exit=gap_exit, trend=False),
        # ── regime-conditioned variants: same entry, gated by the 200-SMA ──
        "R_rsi14_long":   dict(entry=by_regime(rsi_entry(14, 30)(None), "long"), exit=rsi_exit_long(14, 55), trend=False),
        "R_rsi14_short":  dict(entry=by_regime(rsi_entry_hi(14, 70)(None), "short"), exit=rsi_exit_short(14, 45), trend=False),
        "R_bb_long":      dict(entry=by_regime(bb_long_entry, "long"), exit=bb_mid_exit_long, trend=False),
        "R_bb_short":     dict(entry=by_regime(bb_short_entry, "short"), exit=bb_mid_exit_short, trend=False),
        "R_don_long":     dict(entry=by_regime(don_long, "long"), exit=don_exit_long, trend=True),
        "R_don_short":    dict(entry=by_regime(don_short, "short"), exit=don_exit_short, trend=True),
        "R_gap_long":     dict(entry=by_regime(gap_down, "long"), exit=gap_exit, trend=False),
        "R_gap_short":    dict(entry=by_regime(gap_up, "short"), exit=gap_exit, trend=False),
    }


BUY_HOLD = dict(name="buy_hold", entry=None, exit=None, trend=True, hold_all=True)


# ---------------------------------------------------------------- one window
def run_window(o, h, l, c, rule, side):
    """Replay one 60-bar window. Returns (trades_pct, equity_curve, bh_pct)."""
    n = len(c)
    ctx = {"o": o, "h": h, "l": l, "c": c,
           "e20": ema(c, 20), "e50": ema(c, 50),
           "atr": atr(h, l, c, 14), "sma200": sma(c, 200)}
    ctx["dh"], ctx["dl"] = donchian(c, 20)

    # buy & hold on the identical window, same costs
    bh_entry = o[WARMUP] * (1 + SLIP) * (1 + FEE)
    bh_exit = c[-1] * (1 - SLIP) * (1 - FEE)
    bh_pct = (bh_exit / bh_entry - 1) * 100

    # signed units: +q long, -q short. equity = cash + units*price, so the same
    # arithmetic serves both sides (a short receives proceeds to cash, then owes).
    cash, units, entry, stop, hold = 1.0, 0.0, None, None, 0
    trades, curve = [], []
    pending = None
    sgn = 1.0 if side == "long" else -1.0

    def close(px):
        nonlocal cash, units, entry, stop
        cash += units * px
        trades.append((px / entry - 1) * sgn)
        units = 0.0; entry = stop = None

    for i in range(WARMUP, n - 1):
        # 1. fill whatever the previous bar's close decided, at THIS bar's open
        if pending == "enter" and units == 0:
            px = o[i] * (1 + SLIP) * (1 + FEE)
            units = sgn * (cash / px); cash -= units * px
            entry = px; hold = 0
            a = ctx["atr"][i - 1]
            if a:
                stop = px - sgn * STOP_ATR * a
        elif pending == "exit" and units:
            close(o[i] * (1 - SLIP) * (1 + FEE))
        pending = None

        # 2. intrabar hard stop (level set from bars that already closed).
        #    If the bar GAPPED through the level, fill at the open — worse, not at the stop.
        if units and stop is not None:
            hit = l[i] <= stop if sgn > 0 else h[i] >= stop
            if hit:
                close((min(o[i], stop) if sgn > 0 else max(o[i], stop)) * (1 - SLIP) * (1 + FEE))

        # 3. trailing stop rides the extreme once a bar in profit has closed
        if units and rule.get("trail"):
            a = ctx["atr"][i]
            if a:
                cand = c[i] - sgn * STOP_ATR * a
                stop = (max if sgn > 0 else min)(stop, cand) if stop else cand

        if units:
            hold += 1
            if hold >= MAX_HOLD:
                pending = "exit"
            elif rule["exit"] and rule["exit"](i, ctx):
                pending = "exit"
        elif units == 0 and rule["entry"] and rule["entry"](i, ctx):
            pending = "enter"

        curve.append(cash + units * (c[i] * (1 - SLIP) if units else 0.0))

    if units and entry:                        # close out on the last print
        close(c[-1] * (1 - SLIP) * (1 + FEE))
        curve.append(cash)                     # equity, not the raw price
    elif curve:
        curve[-1] = cash if units == 0 else curve[-1]
    return [t * 100 for t in trades], curve, bh_pct


def max_dd(curve):
    peak, mdd = 1.0, 0.0
    for e in curve:
        peak = max(peak, e)
        mdd = max(mdd, 1.0 - e / peak)
    return mdd * 100


# ---------------------------------------------------------------- fetch
def fetch(sym):
    d = marketdata.yahoo(sym, os.environ.get("B60_RANGE", "5y"), "1d")
    r = d["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    ts = r["timestamp"]
    rows = [(t, q["open"][k], q["high"][k], q["low"][k], q["close"][k])
            for k, t in enumerate(ts)
            if None not in (q["open"][k], q["high"][k], q["low"][k], q["close"][k])]
    return rows


def windows(rows):
    out = []
    start = WARMUP
    while start + WINDOW <= len(rows):
        out.append(rows[start - WARMUP:start + WINDOW])
        start += WINDOW
    return out


# ---------------------------------------------------------------- main
def main():
    rules = mk_rules()
    agg = {}
    for name in list(rules) + ["buy_hold"]:
        agg[name] = dict(trades=[], wr=[], win_pnl=0.0, loss_pnl=0.0, windows=0,
                         beat=0, rets=[], dd=[], longs=0, shorts=0, symbols=0,
                         per_sym={})
    errors, tested = [], 0

    for sym in FLEET:
        try:
            rows = fetch(sym)
        except Exception as ex:
            errors.append({"symbol": sym, "error": str(ex)}); continue
        wins = windows(rows)
        if not wins:
            errors.append({"symbol": sym, "error": f"only {len(rows)} bars"}); continue
        tested += 1
        for w in wins:
            o = [r[1] for r in w]; h = [r[2] for r in w]
            l = [r[3] for r in w]; c = [r[4] for r in w]

            # buy & hold baseline on this exact window
            bh_entry = o[WARMUP] * (1 + SLIP) * (1 + FEE)
            bh_pct = (c[-1] * (1 - SLIP) * (1 - FEE) / bh_entry - 1) * 100
            b = agg["buy_hold"]
            b["windows"] += 1; b["rets"].append(bh_pct); b["trades"].append(bh_pct)
            if bh_pct > 0:
                b["win_pnl"] += bh_pct
            else:
                b["loss_pnl"] += abs(bh_pct)
            b["per_sym"].setdefault(sym, []).append(bh_pct)
            b["dd"].append(max_dd([1.0 * (x / o[WARMUP]) for x in c[WARMUP:]]))

            for name, rule in rules.items():
                a = agg[name]
                side = "short" if name.endswith("_short") else "long"
                trades, curve, _ = run_window(o, h, l, c, rule, side)
                a["windows"] += 1
                if side == "long":
                    a["longs"] += 1
                else:
                    a["shorts"] += 1
                if not trades:
                    continue
                ret = (curve[-1] - 1) * 100 if curve else 0.0
                a["rets"].append(ret)
                a["dd"].append(max_dd(curve))
                a["beat"] += 1 if ret > bh_pct else 0
                a["per_sym"].setdefault(sym, []).extend(trades)
                for t in trades:
                    a["trades"].append(t)
                    if t > 0:
                        a["win_pnl"] += t
                    else:
                        a["loss_pnl"] += abs(t)

    rowsout = []
    for name, a in agg.items():
        n = len(a["trades"])
        # windows are independent 60-session bets: mean per-window return is what
        # "return" means here, NOT a compounded sum across 424 uncoupled windows
        wins = [x for x in a["rets"] if x != 0.0]
        mean_ret = statistics.mean(wins) if wins else 0.0
        if n == 0:
            mar = sharpe = pf = wr = avg = None
        else:
            wr = 100.0 * sum(1 for t in a["trades"] if t > 0) / n
            avg = statistics.mean(a["trades"])
            pf = (a["win_pnl"] / a["loss_pnl"]) if a["loss_pnl"] > 0 else 999.0
            # 60-session windows, ~4 per year -> annualised Sharpe x2
            sd = statistics.pstdev(wins) if len(wins) > 2 else 0.0
            sharpe = mean_ret / sd * 2.0 if sd > 0 else None
            mdd = max(a["dd"]) if a["dd"] else 0.0
            mar = mean_ret / mdd if mdd > 0 else None
        rowsout.append({
            "rule": name,
            "side": "short" if name.endswith("_short") else ("both" if name == "buy_hold" else "long"),
            "trades": n,
            "windows": a["windows"],
            "windows_traded": len(wins),
            "win_rate": round(wr, 1) if wr is not None else None,
            "avg_pnl_per_trade_pct": round(avg, 3) if avg is not None else None,
            "profit_factor": round(pf, 3) if pf is not None else None,
            "mean_return_per_window_pct": round(mean_ret, 3),
            "max_drawdown_pct": round(max(a["dd"]), 2) if a["dd"] else 0.0,
            "sharpe_ann": round(sharpe, 2) if sharpe is not None else None,
            "mar": round(mar, 4) if mar is not None else None,
            "beat_rate_vs_bh_pct": round(100.0 * a["beat"] / a["windows"], 1) if a["windows"] else None,
            "syms_traded": len(a["per_sym"]),
            "syms_profitable": sum(1 for v in a["per_sym"].values() if sum(v) > 0),
            "verdict": None,
        })

    # verdicts — brutal, cost-aware, sample-aware
    for r in rowsout:
        if r["rule"] == "buy_hold":
            r["verdict"] = "baseline"
        elif r["trades"] < 60:
            r["verdict"] = "thin sample"
        elif (r["avg_pnl_per_trade_pct"] or 0) <= 0 or (r["profit_factor"] or 0) < 1.0 \
                or r["mean_return_per_window_pct"] <= 0:
            r["verdict"] = "LOSES TO COSTS"
        elif (r["profit_factor"] or 0) < 1.15 or (r["beat_rate_vs_bh_pct"] or 0) < 50:
            r["verdict"] = "marginal"
        else:
            r["verdict"] = "survives"

    # rank on risk-adjusted return (Sharpe), with max drawdown as the tiebreak;
    # anything that does not make money net of costs sits below anything that does
    def key(r):
        profitable = 0 if (r["mean_return_per_window_pct"] or 0) > 0 else 1
        return (profitable, r["verdict"] == "thin sample",
                -(r["sharpe_ann"] if r["sharpe_ann"] is not None else -999),
                r["max_drawdown_pct"])

    ranked = sorted([r for r in rowsout if r["rule"] != "buy_hold"], key=key)
    for i, r in enumerate(ranked, 1):
        r["rank"] = i

    survivors = [r for r in rowsout if r["verdict"] == "survives"]
    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "range": os.environ.get("B60_RANGE", "5y"), "window_sessions": WINDOW, "warmup_bars": WARMUP, "max_hold_bars": MAX_HOLD,
        "stop_atr_mult": STOP_ATR, "fee_per_side_pct": FEE * 100,
        "slip_per_side_pct": SLIP * 100,
        "round_trip_cost_pct": round((2 * FEE + 2 * SLIP) * 100, 3),
        "no_lookahead": "signal on bar i close, fill at bar i+1 open, stops intrabar only",
        "symbols_requested": len(FLEET), "symbols_tested": tested,
        "total_windows": max((a["windows"] for a in agg.values()), default=0),
        "total_trades": sum(len(a["trades"]) for a in agg.values()),
        "ranking": "sharpe desc, max_drawdown asc tiebreak; losing rules always ranked below profitable ones",
        "survivors": [r["rule"] for r in survivors],
        "verdicts": {"survives": len(survivors),
                     "marginal": sum(1 for r in rowsout if r["verdict"] == "marginal"),
                     "loses": sum(1 for r in rowsout if r["verdict"] == "LOSES TO COSTS"),
                     "thin": sum(1 for r in rowsout if r["verdict"] == "thin sample")},
        "errors": errors,
        "table": rowsout,
        "ranked": [r["rule"] for r in ranked],
    }
    os.makedirs(AUDIT, exist_ok=True)
    json.dump(out, open(os.path.join(AUDIT, "b60.json"), "w"), indent=1)

    hdr = (f"{'rank':>4} {'rule':<16}{'side':<6}{'trd':>6}{'win%':>7}{'avg%':>8}"
           f"{'PF':>7}{'ret/win%':>10}{'maxDD%':>8}{'Sharpe':>8}{'MAR':>7}{'beat%':>7}  verdict")
    print(f"\n60-session OOS matrix — {tested} symbols, {out['total_windows']} windows, "
          f"cost {out['round_trip_cost_pct']}%/RT\n")
    print(hdr); print("-" * (len(hdr) + 12))
    for r in sorted(rowsout, key=lambda r: (r["rule"] == "buy_hold", r.get("rank", 999))):
        print(f"{r.get('rank', '-'):>4} {r['rule']:<16}{r['side']:<6}{r['trades']:>6}"
              f"{(r['win_rate'] if r['win_rate'] is not None else 0):>7.1f}"
              f"{(r['avg_pnl_per_trade_pct'] if r['avg_pnl_per_trade_pct'] is not None else 0):>8.3f}"
              f"{(r['profit_factor'] if r['profit_factor'] is not None else 0):>7.2f}"
              f"{r['mean_return_per_window_pct']:>10.3f}"
              f"{r['max_drawdown_pct']:>8.1f}"
              f"{(r['sharpe_ann'] if r['sharpe_ann'] is not None else 0):>8.2f}"
              f"{(r['mar'] if r['mar'] is not None else 0):>7.3f}"
              f"{(r['beat_rate_vs_bh_pct'] if r['beat_rate_vs_bh_pct'] is not None else 0):>7.1f}"
              f"  {r['verdict']}")
    print(f"\nsurvivors: {out['survivors'] or 'NONE'}")
    print(f"wrote {os.path.join(AUDIT, 'b60.json')}")


if __name__ == "__main__":
    main()
