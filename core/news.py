"""news.py — RSS/Atom headlines + lexicon sentiment gate. Stdlib only."""
import re, time, urllib.request, xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0"}
POS = set("surge soars rally gains beat record bullish upgrade breakout profit growth strong".split())
NEG = set("crash plunge plunge sink fears bearish downgrade lawsuit fraud collapse warning layoffs bubble liquidation selloff".split())

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "ignore")

def headlines(url, n=10):
    xml = fetch(url)
    items = []
    try:
        root = ET.fromstring(xml)
        for it in root.iter("item"):
            t = it.findtext("title") or ""
            d = it.findtext("pubDate") or ""
            l = it.findtext("link") or ""
            items.append({"title": t.strip(), "date": d.strip(), "link": l.strip()})
            if len(items) >= n: break
        if not items:  # Atom
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for it in root.findall("a:entry", ns)[:n]:
                items.append({"title": (it.findtext("a:title", "", ns) or "").strip(),
                              "date": (it.findtext("a:updated", "", ns) or "").strip(),
                              "link": (it.find("a:link", ns).get("href") if it.find("a:link", ns) is not None else "")})
    except ET.ParseError:
        pass
    return items

def sentiment(title):
    words = set(re.findall(r"[a-z']+", title.lower()))
    p, n = len(words & POS), len(words & NEG)
    return "pos" if p > n else ("neg" if n > p else "neutral")

def check():
    h = headlines("https://www.federalreserve.gov/feeds/press_all.xml", 3)
    return f" Fed RSS ok, {len(h)} items" if h else "Fed RSS empty"

def run(p):
    out = []
    for url in p.get("source", {}).get("feeds", []):
        try:
            for h in headlines(url, p.get("source", {}).get("per_feed", 8)):
                h["sentiment"] = sentiment(h["title"])
                h["feed"] = url
                out.append(h)
        except Exception as e:
            out.append({"feed": url, "error": str(e)[:120]})
        time.sleep(1.0)
    return {"bot": p.get("name"), "headlines": out[:p.get("limit", 20)]}
