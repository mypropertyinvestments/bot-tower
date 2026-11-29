"""filings.py — SEC EDGAR watch engine (submissions JSON + full-text search)."""
import json, time, urllib.request

UA = {"User-Agent": "bot-tower research admin@example.com"}
SUB = "https://data.sec.gov/submissions/CIK{cik10}.json"
FTS = "https://efts.sec.gov/LATEST/search-index?q={q}&dateRange=custom&startdt={start}&enddt={end}&forms={forms}"

def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def check():
    d = _get("https://www.sec.gov/files/company_tickers.json")
    return f"EDGAR ticker map: {len(d)} companies"

def recent(cik, forms=("10-K","10-Q","8-K","13F-HR","SC 13D","4"), n=10):
    cik10 = str(cik).zfill(10)
    d = _get(SUB.format(cik10=cik10))
    r = d.get("filings", {}).get("recent", {})
    out = []
    for i, form in enumerate(r.get("form", [])[:60]):
        if form in forms:
            acc = str(r.get("accessionNumber", [""])[i] or "")
            doc = str(r.get("primaryDocument", [""])[i] or "").lstrip("/")
            # EDGAR document URLs live under /Archives/edgar/data/<cik>/<accession-nodash>/
            nodash = acc.replace("-", "")
            url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik10)}/{nodash}/{doc}"
                   if acc and doc else "")
            out.append({"form": form, "date": r["filingDate"][i],
                        "doc": url, "accession": acc})
        if len(out) >= n: break
    return out

def run(p):
    src = p.get("source", {})
    out = {}
    for cik in src.get("ciks", []):
        try: out[str(cik)] = recent(cik, tuple(src.get("forms", ("10-K","10-Q","8-K","4"))))
        except Exception as e: out[str(cik)] = f"error: {e}"
        time.sleep(0.6)  # SEC rate limit 10 req/s — be polite
    return {"bot": p.get("name"), "filings": out}
