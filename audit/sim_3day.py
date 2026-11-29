#!/usr/bin/env python3
"""sim_3day.py — replay recent sessions through the REAL detector engine, no lookahead.

For each symbol x each of the last N complete sessions:
  * visible window = every bar up to and including that session's first bar
  * the actual rule set from the 06_technicals floor is evaluated on the visible window
    (same code path a live bot uses — not a parallel reimplementation)
  * first firing rule's side is taken, scored against the realized next 6 bars
  * round-trip costs charged both ways; long-only baseline computed on identical windows

Output: audit/simulation.json
"""
import os, sys, json, glob, time, yaml
from datetime import datetime, timezone
from collections import defaultdict, Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "core"))
import marketdata, detector

AUDIT = os.path.join(ROOT, "audit")
FEE, SLIP = 0.00045, 0.0002
COST_RT = 2 * FEE + 2 * SLIP
REPLAY_DAYS = int(os.environ.get("REPLAY_DAYS", "3"))
HORIZON = int(os.environ.get("SIM_HORIZON", "6"))
SYMBOLS = os.environ.get("SIM_SYMBOLS", "SPY,QQQ,AAPL,NVDA,MSFT,TSLA,AMD,META").split(",")


def rule_sets():
    """Collect distinct rule sets actually shipped on the technicals floor."""
    out = []
    for f in sorted(glob.glob(os.path.join(ROOT, "profiles", "06_technicals", "*.yaml"))):
        p = yaml.safe_load(open(f)) or {}
        rules = p.get("rules") or p.get("source", {}).get("rules") or []
        if rules:
            out.append((p.get("name"), rules))
    return out


def cuts_for(pairs, n):
    days = defaultdict(list)
    for ts, _ in pairs:
        days[datetime.fromtimestamp(ts, tz=timezone.utc).date()].append(ts)
    return [sorted(v)[0] for _, v in sorted(days.items()) if len(v) >= 6][-n:]


def evaluate(rules, closes):
    """First firing rule decides the side. Mirrors detector._eval semantics."""
    for r in rules:
        hit, detail = detector._eval(r, closes)
        if hit:
            return (r.get("side") or "long"), detail
    return None, None


def main():
    sets = rule_sets()
    rows = []
    for sym in SYMBOLS:
        try:
            pairs = marketdata.yahoo_ohlc(sym, "1mo", "1h")
        except Exception as ex:
            rows.append({"symbol": sym, "error": str(ex)}); continue
        closes = [c for _, c in pairs]
        for cut in cuts_for(pairs, REPLAY_DAYS):
            idx = [i for i, (ts, _) in enumerate(pairs) if ts <= cut]
            if len(idx) < 60:
                continue
            entry_i = idx[-1]
            if entry_i + HORIZON >= len(closes):
                continue
            vis = closes[:entry_i + 1]
            realized = (closes[entry_i + HORIZON] - closes[entry_i]) / closes[entry_i]
            for name, rules in sets:
                side, detail = evaluate(rules, vis)
                if not side:
                    continue
                pnl = realized if side == "long" else -realized
                rows.append({"symbol": sym, "bot": name, "cut":
                             datetime.fromtimestamp(cut, tz=timezone.utc).isoformat(),
                             "side": side, "detail": detail,
                             "baseline_pct": round(realized * 100, 3),
                             "pnl_pct": round((pnl - COST_RT) * 100, 3)})

    traded = [r for r in rows if "pnl_pct" in r]
    wins = [r for r in traded if r["pnl_pct"] > 0]
    beat = [r for r in traded if r["pnl_pct"] > r["baseline_pct"]]
    per_bot = {}
    for r in traded:
        b = per_bot.setdefault(r["bot"], {"n": 0, "wins": 0, "pnl": 0.0})
        b["n"] += 1; b["wins"] += 1 if r["pnl_pct"] > 0 else 0
        b["pnl"] = round(b["pnl"] + r["pnl_pct"], 3)

    # per-trade hit rate (rows are bot x window, so a bot firing on 6 windows counts 6)
    summary = {
        "windows": len(rows), "trades": len(traded), "wins": len(wins),
        "win_rate": round(100 * len(wins) / len(traded), 1) if traded else None,
        "avg_pnl_per_trade_pct": round(sum(r["pnl_pct"] for r in traded) / len(traded), 3) if traded else None,
        "avg_pnl_per_bot_pct": round(sum(v["pnl"] for v in per_bot.values()) / len(per_bot), 3) if per_bot else None,
        "bots_profitable": sum(1 for v in per_bot.values() if v["pnl"] > 0),
        "bots_tested": len(per_bot),
        "total_pnl_pct": round(sum(r["pnl_pct"] for r in traded), 3) if traded else None,
        "baseline_avg_pct": round(sum(r["baseline_pct"] for r in traded) / len(traded), 3) if traded else None,
        "beat_baseline": len(beat), "long": sum(1 for r in traded if r["side"] == "long"),
        "short": sum(1 for r in traded if r["side"] == "short"),
        "rule_sets_tested": len(sets), "cost_rt_pct": round(COST_RT * 100, 3),
        "horizon_h": HORIZON, "replay_days": REPLAY_DAYS, "no_lookahead": True,
        "per_bot": per_bot,
    }
    out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "summary": summary, "rows": rows}
    json.dump(out, open(os.path.join(AUDIT, "simulation.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))
    best = sorted(per_bot.items(), key=lambda kv: -kv[1]["pnl"])[:5]
    print("\nbest rule sets:", json.dumps(dict(best), indent=1))


if __name__ == "__main__":
    main()
