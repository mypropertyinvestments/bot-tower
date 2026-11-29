"""journal.py — markdown/jsonl trade log + scorecard."""
import re
import json, os, time

DIR = os.path.expanduser(os.environ.get("TOWER_JOURNAL", "~/.bot-tower/journal"))

def _safe(n):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(n))[:60]

def log(bot, entry, data=None):
    os.makedirs(DIR, exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M")
    bot = _safe(bot)
    with open(os.path.join(DIR, f"{bot}.md"), "a") as f:
        f.write(f"- **{ts}** {entry}\n")
    if data:
        with open(os.path.join(DIR, f"{bot}.jsonl"), "a") as f:
            f.write(json.dumps({"ts": ts, **data}) + "\n")

def scorecard(bot):
    path = os.path.join(DIR, f"{_safe(bot)}.jsonl")
    if not os.path.exists(path): return {"trades": 0}
    rows = [json.loads(l) for l in open(path)]
    pls = [r.get("pnl_pct") for r in rows if r.get("pnl_pct") is not None]
    wins = [p for p in pls if p > 0]
    return {"trades": len(rows), "closed": len(pls),
            "win_rate": round(len(wins)/len(pls)*100,1) if pls else None,
            "avg_pnl_pct": round(sum(pls)/len(pls),3) if pls else None}

def check():
    os.makedirs(DIR, exist_ok=True); return f"journal dir ok: {DIR}"

def run(p):
    if p.get("action") == "scorecard":
        return {"bot": p["name"], **scorecard(p["name"])}
    log(p["name"], p.get("entry","(empty)"), p.get("data"))
    return {"bot": p["name"], "logged": True}
