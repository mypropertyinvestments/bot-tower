#!/usr/bin/env python3
"""build_cik_map.py — ticker -> CIK map from SEC's own company_tickers.json.
Cached to tools/cik_map.json so profile generation is offline-repeatable."""
import json, urllib.request, os

UA = {"User-Agent": "bot-tower research admin@example.com"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cik_map.json")

if os.path.exists(OUT):
    d = json.load(open(OUT))
    print(f"cached: {len(d)} tickers")
    raise SystemExit

req = urllib.request.Request("https://www.sec.gov/files/company_tickers.json", headers=UA)
with urllib.request.urlopen(req, timeout=40) as r:
    raw = json.loads(r.read().decode())

m = {}
for row in raw.values():
    t = str(row.get("ticker", "")).upper().strip()
    c = str(row.get("cik_str", "")).strip()
    n = row.get("title", "")
    if t and c and t.isalpha():
        m[t] = {"cik": c.zfill(10), "name": n}
json.dump(m, open(OUT, "w"), indent=0)
print(f"built: {len(m)} tickers -> CIK")
print("samples:", list(m.items())[:3])
