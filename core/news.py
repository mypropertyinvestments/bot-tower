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

STOP = {"the", "a", "an", "and", "or", "for", "of", "to", "in", "on", "with", "bot",
        "desk", "news", "daily", "your", "that", "this", "from", "into", "about",
        "scanner", "monitor", "watch", "brief", "report", "market", "markets"}

# Template filler that appears across most bots — measured, not guessed. These are
# the words that made 60 bots keyword-collide onto the same six terms.
COMMON = {"morning", "crypto", "you", "stocks", "stock", "tracks", "watchlist", "tech",
          "one", "short", "alerts", "digest", "sources", "macro", "weekday", "new",
          "sourced", "reddit", "roundup", "official", "blogs", "products", "energy",
          "model", "models", "pulse", "wire", "bot", "automated", "ai", "real", "time"}


def keywords(p, n=6):
    """Terms this bot cares about, taken from its TITLE first (titles are specific)
    then its description. Words common to most bots are dropped via COMMON, which
    is what stops "roundup"/"morning" from making every bot identical."""
    out, seen = [], set()
    for part in (p.get("title", ""), p.get("description", "")):
        for w in re.findall(r"[a-z][a-z0-9\-]{2,}", part.lower()):
            if w in STOP or w in COMMON or w in seen:
                continue
            seen.add(w)
            out.append(w)
            if len(out) >= n:
                return out
    return out


def run(p):
    out = []
    kws = keywords(p)
    for url in p.get("source", {}).get("feeds", []):
        try:
            for h in headlines(url, p.get("source", {}).get("per_feed", 8)):
                h["sentiment"] = sentiment(h["title"])
                h["feed"] = url
                out.append(h)
        except Exception as e:
            out.append({"feed": url, "error": str(e)[:120]})
        time.sleep(1.0)
    hits = [h for h in out if h.get("title") and
            any(k in h["title"].lower() for k in kws)]
    # rank by how many of the bot's terms a headline actually carries, so even a
    # thin day returns the most on-topic items instead of raw feed order
    def score(h):
        t = (h.get("title") or "").lower()
        return sum(1 for k in kws if k in t)
    body = sorted(hits, key=score, reverse=True) if len(hits) >= 3 else \
        sorted([h for h in out if h.get("title")], key=score, reverse=True)
    return {"bot": p.get("name"), "keywords": kws,
            "relevant": len(hits), "total": len(out),
            "headlines": body[:p.get("limit", 20)]}
