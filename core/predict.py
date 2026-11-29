"""predict.py — prediction-market tracking + calibration ledger (stdlib only)."""
import json, time, urllib.request, os

STATE = os.path.expanduser(os.environ.get("TOWER_STATE", "~/.bot-tower/state"))

def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def check():
    try:
        d = _get("https://gamma-api.polymarket.com/markets?limit=1&active=true&closed=false")
        return f"Polymarket gamma ok ({len(d)} sample)"
    except Exception as e:
        return f"polymarket unreachable: {str(e)[:60]}"

def polymarket(search, limit=5):
    d = _get(f"https://gamma-api.polymarket.com/markets?limit={limit}&active=true&closed=false&order=volumeNum&ascending=false")
    q = search.lower()
    hits = [m for m in d if q in (m.get("question","")+m.get("slug","")).lower()] or d[:limit]
    return [{"question": m.get("question"), "yes": m.get("outcomePrices"),
             "volume": m.get("volumeNum"), "end": m.get("endDate")} for m in hits]

def record_forecast(bot, question, prob, source="model"):
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "forecasts.jsonl"), "a") as f:
        f.write(json.dumps({"ts": time.time(), "bot": bot, "q": question,
                            "p": prob, "source": source, "resolved": None}) + "\n")

def calibration(bot=None):
    path = os.path.join(STATE, "forecasts.jsonl")
    if not os.path.exists(path): return {"forecasts": 0}
    rows = [json.loads(l) for l in open(path) if l.strip()]
    if bot: rows = [r for r in rows if r["bot"] == bot]
    done = [r for r in rows if r.get("resolved") is not None]
    if not done: return {"forecasts": len(rows), "resolved": 0}
    brier = sum((r["p"] - (1 if r["resolved"] else 0))**2 for r in done) / len(done)
    return {"forecasts": len(rows), "resolved": len(done), "brier": round(brier, 4)}

def run(p):
    src = p.get("source", {})
    out = {"bot": p.get("name")}
    if src.get("kind") == "polymarket":
        out["markets"] = polymarket(src.get("search",""), src.get("limit",5))
    if p.get("action") == "calibration":
        out["calibration"] = calibration(p.get("name"))
    return out
