"""riskgate.py — pre-trade veto checks on a strategy spec. No network."""
import math

def veto(spec):
    """spec: {name, instrument, max_leverage, stop_loss_pct, take_profit_pct,
              win_rate_expect, avg_win_pct, avg_loss_pct, trades_per_day, fee_pct}
    Returns (allow: bool, reasons: [str], score: 0-100)."""
    reasons, score = [], 100
    lev = spec.get("max_leverage", 1)
    if lev > 3: reasons.append(f"leverage {lev}x > 3x cap"); score -= 30
    if lev > 1.5: score -= 10
    stop = spec.get("stop_loss_pct")
    if not stop: reasons.append("no stop loss defined"); score -= 40
    elif stop > 20: reasons.append(f"stop {stop}% too wide"); score -= 15
    wr = spec.get("win_rate_expect"); aw = spec.get("avg_win_pct"); al = spec.get("avg_loss_pct")
    if wr and aw and al:
        ev = wr*aw - (1-wr)*al
        fee_drag = spec.get("trades_per_day",0) * spec.get("fee_pct",0.0009) * 100
        if ev - fee_drag <= 0:
            reasons.append(f"negative expectancy {ev:.2f}% - fee drag {fee_drag:.2f}%"); score -= 50
        else: score += 10
    else:
        reasons.append("incomplete payoff estimates (wr/avg_win/avg_loss)"); score -= 20
    if spec.get("backtest_days", 0) < 30:
        reasons.append("backtest < 30 days"); score -= 15
    return (score >= 60, reasons, max(0, min(100, score)))

def check(): return "ok"

def run(p):
    spec = p.get("spec", {})
    allow, reasons, score = veto(spec)
    return {"bot": p.get("name"), "strategy": spec.get("name","?"),
            "verdict": "ALLOW" if allow else "VETO", "score": score, "reasons": reasons}
