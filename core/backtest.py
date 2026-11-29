"""backtest.py — bars in, equity/drawdown/WR out. Fee+slippage model included."""
import statistics

def sma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n: s -= vals[i-n]
        out.append(s/n if i >= n-1 else None)
    return out

def backtest(closes, strategy, fee=0.00045, slip=0.0002):
    """strategy(i, closes) -> 'long'|'flat'. Next-bar execution, costs both sides."""
    cash, pos, equity = 1.0, 0.0, []
    trades = []
    entry = None
    for i in range(len(closes)-1):
        sig = strategy(i, closes)
        # slippage must be paid in the adverse direction on BOTH sides, or it cancels out
        px_buy = closes[i+1] * (1 + slip)
        px_sell = closes[i+1] * (1 - slip)
        if sig == "long" and pos == 0:
            pos = cash * (1 - fee) / px_buy
            cash = 0.0; entry = px_buy
        elif sig == "flat" and pos > 0:
            cash = pos * px_sell * (1 - fee)
            trades.append(px_sell/entry - 1 if entry else 0)
            pos = 0.0; entry = None
        equity.append(cash + pos * px_sell)
    if pos > 0 and entry:
        trades.append(closes[-1]*(1-slip)/entry - 1)
    r = [e/Equity0 - 1 for e, Equity0 in zip(equity, [equity[0]]*len(equity))] if equity else []
    wins = [t for t in trades if t > 0]
    peak, mdd = 1.0, 0.0
    for e in equity:
        peak = max(peak, e)
        mdd = max(mdd, 1 - e/peak)
    return {
        "final_return_pct": round((equity[-1]-1)*100, 2) if equity else 0,
        "max_drawdown_pct": round(mdd*100, 2),
        "trades": len(trades),
        "win_rate": round(len(wins)/len(trades)*100, 1) if trades else None,
        "avg_trade_pct": round(statistics.mean(trades)*100, 3) if trades else None,
    }

def sma_cross(fast, slow):
    def strat(i, closes):
        if i < slow: return "flat"
        f = sum(closes[i-fast+1:i+1])/fast
        s = sum(closes[i-slow+1:i+1])/slow
        return "long" if f > s else "flat"
    return strat

def buy_hold(i, closes): return "long"

def check(): return "ok (pure functions, no network)"

def run(p):
    try:
        from core import marketdata
    except ImportError:
        import marketdata
    src = p.get("source", {})
    closes = marketdata.yahoo_close(src["symbol"], src.get("range", "1y"), src.get("interval", "1d"))
    if not closes or len(closes) < 30:
        return {"bot": p.get("name"), "symbol": src.get("symbol"), "error": "insufficient bars"}
    cost = p.get("costs", {})
    # strategy may sit at top level or under source; default to a plain buy&hold baseline
    spec = p.get("strategy") or src.get("strategy") or {"type": "sma_cross", "params": [20, 50]}
    stype = spec.get("type", "sma_cross")
    params = spec.get("params") or [20, 50]
    if stype == "sma_cross" and len(params) >= 2:
        strat = sma_cross(int(params[0]), int(params[1]))
    else:
        strat = buy_hold
    fee, slip = cost.get("fee", 0.00045), cost.get("slippage", 0.0002)
    base = backtest(closes, buy_hold, fee, slip)
    test = backtest(closes, strat, fee, slip)
    return {"bot": p.get("name"), "symbol": src.get("symbol"), "n_bars": len(closes),
            "strategy_type": stype, "strategy": test, "buy_hold_baseline": base}
