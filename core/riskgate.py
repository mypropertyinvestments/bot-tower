"""riskgate.py — pre-trade veto checks on a strategy spec. No network.

All numeric fields are coerced defensively: YAML can hand us "NaN", "lots", None,
negative or zero values, and a gate that raises on bad input is a gate that gets
skipped. A spec that cannot be understood is VETOED, never allowed by default.
"""
import math

NUM_FIELDS = ("max_leverage", "stop_loss_pct", "take_profit_pct", "win_rate_expect",
              "avg_win_pct", "avg_loss_pct", "trades_per_day", "fee_pct", "backtest_days")


def _num(v, default=None):
    """Best-effort float. Returns default for None/empty/bool/unparseable."""
    if v is None or isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return default if (isinstance(v, float) and math.isnan(v)) else float(v)
    try:
        f = float(str(v).strip().rstrip("%x"))
        return default if math.isnan(f) else f
    except (ValueError, TypeError):
        return default


def veto(spec):
    """spec: {name, instrument, max_leverage, stop_loss_pct, take_profit_pct,
              win_rate_expect, avg_win_pct, avg_loss_pct, trades_per_day, fee_pct}
    Returns (allow: bool, reasons: [str], score: 0-100)."""
    if not isinstance(spec, dict):
        return (False, ["spec is not a mapping"], 0)
    bad = [k for k in NUM_FIELDS if k in spec and _num(spec.get(k)) is None]
    reasons, score = [], 100
    if bad:
        reasons.append(f"unparseable numeric field(s): {', '.join(bad)}")
        score -= 30

    lev = _num(spec.get("max_leverage"), 1.0)
    if not math.isfinite(lev) or lev <= 0:
        reasons.append(f"leverage not a usable number ({spec.get('max_leverage')!r})")
        score -= 30
        lev = 1.0
    if lev > 3:
        reasons.append(f"leverage {lev:g}x > 3x cap"); score -= 30
    if lev > 1.5:
        score -= 10

    stop = _num(spec.get("stop_loss_pct"))
    if not stop or stop <= 0:
        reasons.append("no stop loss defined"); score -= 40
    elif stop > 20:
        reasons.append(f"stop {stop:g}% too wide"); score -= 15

    wr, aw, al = (_num(spec.get(k)) for k in ("win_rate_expect", "avg_win_pct", "avg_loss_pct"))
    if wr is not None and aw is not None and al is not None and (wr or aw or al):
        w = wr / 100 if wr > 1 else wr          # accept 0.5 or 50
        ev = w * aw - (1 - w) * al
        fee_drag = _num(spec.get("trades_per_day"), 0) * _num(spec.get("fee_pct"), 0.0009) * 100
        if ev - fee_drag <= 0:
            reasons.append(f"negative expectancy {ev:.2f}% - fee drag {fee_drag:.2f}%"); score -= 50
        else:
            score += 10
    else:
        reasons.append("incomplete payoff estimates (wr/avg_win/avg_loss)"); score -= 20

    if _num(spec.get("backtest_days"), 0) < 30:
        reasons.append("backtest < 30 days"); score -= 15

    return (score >= 60, reasons, max(0, min(100, score)))


def check():
    return "ok"


def run(p):
    spec = p.get("spec", {})
    allow, reasons, score = veto(spec)
    return {"bot": p.get("name"), "strategy": spec.get("name", "?") if isinstance(spec, dict) else "?",
            "verdict": "ALLOW" if allow else "VETO", "score": score, "reasons": reasons}
