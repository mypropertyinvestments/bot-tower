"""desk.py — multi-seat analyst debate. Optional LLM (any OpenAI-compatible endpoint);
degrades to deterministic templated verdicts when no LLM configured."""
import json, os, re, urllib.request

def _llm(messages, timeout=60):
    base = os.environ.get("TOWER_LLM_BASE")      # e.g. http://localhost:3001/v1
    key  = os.environ.get("TOWER_LLM_KEY", "sk-noauth")
    model= os.environ.get("TOWER_LLM_MODEL", "default")
    if not base: return None
    body = json.dumps({"model": model, "messages": messages, "max_tokens": 500}).encode()
    req = urllib.request.Request(f"{base}/chat/completions", data=body,
        headers={"Content-Type":"application/json","Authorization":f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())["choices"][0]["message"]["content"]
    except Exception:
        return None

SEATS = ["macro", "technicals", "flows", "risk"]
def debate(topic, facts):
    verdicts, used_llm = {}, False
    for seat in SEATS:
        prompt = (f"You are the {seat} analyst on a trading desk. Topic: {topic}\n"
                  f"Facts: {json.dumps(facts)[:1500]}\n"
                  f"Give: (1) your read in 2 sentences (2) bias BULL/BEAR/NEUTRAL (3) one risk.")
        out = _llm([{"role":"user","content":prompt}])
        if out: used_llm = True
        else:
            bias = "NEUTRAL"
            if any(w in json.dumps(facts).lower() for w in ("surge","beat","rally")): bias="BULL"
            if any(w in json.dumps(facts).lower() for w in ("crash","plunge","fraud")): bias="BEAR"
            out = f"[template] {seat} sees no decisive edge; bias {bias}; risk = regime change."
        verdicts[seat] = out
    # per-seat bias is decided by the bias token, not by any mention of the other word
    bulls = sum(1 for v in verdicts.values() if re.search(r"bias\s+BULL", v, re.I))
    bears = sum(1 for v in verdicts.values() if re.search(r"bias\s+BEAR", v, re.I))
    tally = "BULL" if bulls > bears else ("BEAR" if bears > bulls else "SPLIT")
    return {"topic": topic, "seats": verdicts, "tally": tally, "bulls": bulls, "bears": bears, "llm": used_llm}

def check():
    return "LLM configured" if os.environ.get("TOWER_LLM_BASE") else "no LLM (template mode)"

def run(p):
    return debate(p.get("topic","market"), p.get("facts", {}))
