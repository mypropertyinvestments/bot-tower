"""macro.py — FRED series engine."""
import urllib.request

def series(series_id, n=5):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    with urllib.request.urlopen(url, timeout=25) as r:
        lines = r.read().decode().strip().splitlines()
    return lines[-n:]

CHECK_IDS = ["DGS10"]

def check():
    v = series("DGS10", 1)[0]
    return f"DGS10 last: {v}"

def run(p):
    out = {}
    for sid in p.get("source", {}).get("series", []):
        try:
            out[sid] = series(sid, p.get("source", {}).get("last", 5))
        except Exception as e:
            out[sid] = f"error: {e}"
    return {"bot": p.get("name"), "series": out}
