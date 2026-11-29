#!/usr/bin/env python3
"""rebuild_catalog.py — authoritative re-harvest WITH descriptions.
Root cause of the hollow tower: the old parser read `p.gb-desc` but the live page
emits `p.gb-about`, so all 315 descriptions became "" and every downstream
purpose-aware branch ran on empty input.

Writes /tmp/tower_catalog.json with {index, id, cat, mode, by, name, desc, xai}.
"""
import re, json, html

out = open('/tmp/tower_page.html').read()
CAT_CODE = {"desk": "01_desks", "backtest": "02_backtesting", "risk": "03_risk",
            "pm": "04_prediction", "options": "05_options", "signals": "06_technicals",
            "stocks": "07_stocks", "crypto": "08_crypto", "forex": "09_forex",
            "macro": "10_macro", "news": "11_news", "ai": "12_ainews"}

rows = []
for m in re.finditer(r'<li class="gb-card"([^>]*)>', out):
    attrs = m.group(1)
    def a(n):
        x = re.search(n + r'="([^"]*)"', attrs)
        return x.group(1) if x else None
    idx, bid, cat, mode, by = a('data-i'), a('data-id'), a('data-cat'), a('data-mode'), a('data-by')
    if not bid or cat not in CAT_CODE:
        continue
    seg = out[m.end():m.end() + 3500]
    h3 = re.search(r'<h3[^>]*>(.*?)</h3>', seg, re.S)
    about = re.search(r'<p class="gb-about"[^>]*>(.*?)</p>', seg, re.S)
    xai = re.search(r'href="(https://x\.ai/bot/[A-Za-z0-9_-]+)"', seg)
    strip = lambda s: html.unescape(re.sub(r'<[^>]+>', '', s or '')).strip()
    rows.append({"index": int(idx) if idx else None, "id": bid, "cat": cat,
                 "mode": (mode or "R")[:1], "by": by or "",
                 "name": strip(h3.group(1)) if h3 else f"bot-{bid[:8]}",
                 "desc": strip(about.group(1)) if about else "",
                 "xai": xai.group(1) if xai else f"https://x.ai/bot/{bid}"})

rows.sort(key=lambda r: (r["index"] or 0))
json.dump(rows, open('/tmp/tower_catalog.json', 'w'), indent=1)
withdesc = sum(1 for r in rows if len(r["desc"]) > 20)
print(f"catalog: {len(rows)} | with real description: {withdesc} | floors: {len(set(r['cat'] for r in rows))}")
from collections import Counter
print(dict(Counter(r['cat'] for r in rows)))
print("sample:", rows[0]["name"], "|", rows[0]["desc"][:90])
