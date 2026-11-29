#!/usr/bin/env python3
"""gen_profiles.py — generate all 315 bot YAML profiles from the tower page HTML.
Usage: python3 tools/gen_profiles.py [path/to/tower_page.html]
Downloads nothing; parses a saved copy (fetch with: curl -s https://hft.md/grok-bots/ > tower_page.html).
"""
import re, os, sys, yaml

def slugify(n): return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-"))[:44]

CAT_CODE = {"desk":"01_desks","backtest":"02_backtesting","risk":"03_risk","pm":"04_prediction",
 "options":"05_options","signals":"06_technicals","stocks":"07_stocks","crypto":"08_crypto",
 "forex":"09_forex","macro":"10_macro","news":"11_news","ai":"12_ainews"}
MODE_CODE = {"R":"research","P":"paper","A":"you-approve","T":"you-approve"}
FLOOR_ENGINE = {"01_desks":"desk","02_backtesting":"backtest","03_risk":"riskgate","04_prediction":"predict",
 "05_options":"marketdata","06_technicals":"detector","07_stocks":"filings","08_crypto":"marketdata",
 "09_forex":"marketdata","10_macro":"macro","11_news":"news","12_ainews":"news"}
MACRO_WORDS=["fed","cpi","yield","treasury","rate","inflation","macro","fomc","m2","debt","dollar","recession"]
METAL_WORDS=["gold","silver","xau","xag"]
CRYPTO_WORDS=["bitcoin","btc","eth","ethereum","sol","solana","crypto","perp","funding","on-chain","wallet","defi","token","altcoin","liquidation"]

def refine_engine(floor, desc):
    d = desc.lower()
    if any(w in d for w in MACRO_WORDS): return "macro"
    if any(w in d for w in METAL_WORDS): return "marketdata"
    if any(w in d for w in CRYPTO_WORDS) and floor in ("07_stocks","11_news","12_ainews"): return "marketdata"
    if any(w in d for w in ("edgar","sec","filing","13f","form 4","10-k","8-k")): return "filings"
    if any(w in d for w in ("journal","scorecard","log")) and floor=="03_risk": return "journal"
    if floor=="03_risk": return "riskgate"
    return FLOOR_ENGINE[floor]

def default_source(engine, desc):
    d = desc.lower()
    if engine=="macro":
        series=[]
        for k,sids in {"yield":["DGS10","DGS2"],"inflation":["CPIAUCSL","T10YIE"],
                       "fed":["EFFR","DFF"],"m2":["M2SL"],"dollar":["DTWEXBGS"]}.items():
            if k in d: series+=sids
        return {"series": series or ["DGS10","DGS2","EFFR"]}
    if engine=="marketdata":
        if any(w in d for w in METAL_WORDS): return {"kind":"metal","symbols":["XAU","XAG"]}
        if "solana" in d or re.search(r"\bsol\b", d): return {"kind":"hyperliquid","symbols":["SOL"],"interval":"1h","hours":48}
        if "ethereum" in d or re.search(r"\beth\b", d): return {"kind":"hyperliquid","symbols":["ETH"],"interval":"1h","hours":48}
        if any(w in d for w in CRYPTO_WORDS): return {"kind":"hyperliquid","symbols":["BTC"],"interval":"1h","hours":48}
        m = re.search(r"\b([A-Z]{2,5})\b", desc)
        return {"kind":"yahoo","symbols":[m.group(1) if m else "SPY"],"range":"3mo"}
    if engine=="news":
        feeds=["https://www.federalreserve.gov/feeds/press_all.xml"]
        if "crypto" in d or any(w in d for w in CRYPTO_WORDS): feeds=["https://cointelegraph.com/rss"]
        if any(w in d for w in (" ai ","ai-","openai","model","llm")): feeds=["https://techcrunch.com/feed/"]
        return {"feeds":feeds,"per_feed":8}
    if engine=="filings": return {"ciks":[],"forms":["10-K","10-Q","8-K","4"]}
    if engine=="predict": return {"kind":"polymarket","search":"","limit":5}
    if engine=="onchain": return {"wallets":{}}
    if engine=="riskgate": return {"spec":{"name":"pending-config","max_leverage":1,"stop_loss_pct":5,
        "win_rate_expect":0.5,"avg_win_pct":2,"avg_loss_pct":2,"backtest_days":0}}
    if engine=="backtest": return {"symbol":"SPY","range":"1y","strategy":{"type":"sma_cross","params":[20,50]}}
    if engine=="detector": return {"kind":"yahoo","symbol":"SPY","range":"3mo","rules":[]}
    if engine=="desk": return {"topic":"daily desk brief","facts":{}}
    if engine=="journal": return {"action":"scorecard"}
    return {}

def main(html_path):
    out = open(html_path).read()
    os.makedirs("profiles", exist_ok=True)
    used=set(); made=0
    for tag in re.finditer(r'<li class="gb-card"([^>]*)>', out):
        attrs = tag.group(1)
        def attr(n):
            m = re.search(n + r'="([^"]*)"', attrs); return m.group(1) if m else None
        idx, bid, cat, mode, author = (attr('data-i'), attr('data-id'), attr('data-cat'),
                                       attr('data-mode'), attr('data-by'))
        if not bid or cat not in CAT_CODE: continue
        floor = CAT_CODE[cat]
        seg = out[tag.end():tag.end()+2500]
        h3 = re.search(r'<h3[^>]*>([^<]+)</h3>', seg)
        desc = re.search(r'<p class="gb-desc[^"]*"[^>]*>([^<]+)</p>', seg)
        xai = re.search(r'href="(https://x\.ai/bot/[A-Za-z0-9_-]+)"', seg)
        name = h3.group(1).strip() if h3 else f"bot-{bid[:8]}"
        dtext = desc.group(1).strip()[:300] if desc else ""
        engine = refine_engine(floor, dtext)
        s = slugify(name)
        if (floor,s) in used: s = f"{s}-{engine}"[:44]
        if (floor,s) in used: s = s[:36]+f"-{idx}"
        used.add((floor,s))
        os.makedirs(f"profiles/{floor}", exist_ok=True)
        prof = {"name":s,"title":name,"floor":floor,"engine":engine,
                "mode":MODE_CODE.get(mode,"research"),"description":dtext,
                "origin":{"directory":"hft.md/grok-bots","author":author or "",
                          "grok_bot":xai.group(1) if xai else f"https://x.ai/bot/{bid}"},
                "source":default_source(engine,dtext),"schedule":""}
        with open(f"profiles/{floor}/{s}.yaml","w") as f:
            yaml.safe_dump(prof,f,sort_keys=False,allow_unicode=True)
        made+=1
    print(f"generated {made} profiles")

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv)>1 else "/tmp/tower_page.html"
    main(path)
