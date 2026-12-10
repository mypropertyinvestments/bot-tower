"""jev_gate.py — Jev conviction gate for the Bot Tower (paper).

A rule bot wants to place an order; before it reaches Alpaca, Jev (typesafe/jev-1.13
via OpenRouter /api/alpha/decisions) evaluates the deterministic state and returns
ENDORSE / VETO with a conviction score. Gate policy in code:
  - ENDORSE + conviction >= MIN_CONV → pass
  - anything else → veto (order not placed)

Design laws (from jev-decision-integration skill):
  - deterministic code computes state, Jev only judges
  - confidence gating lives in calling code (below threshold = no action)
  - every decision logged to jsonl for backtesting
"""
import json, os, sys, time, urllib.request
from datetime import datetime, timezone

OPENROUTER_KEY = None
for p in ("~/.hermes/.env",):
    fp = os.path.expanduser(p)
    if os.path.exists(fp):
        for line in open(fp):
            if line.startswith("OPENROUTER_API_KEY="):
                OPENROUTER_KEY = line.split("=", 1)[1].strip().strip('"')
                break
if not OPENROUTER_KEY:
    OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "")

URL = "https://openrouter.ai/api/alpha/decisions"
MODEL = "typesafe/jev-1.13"
MIN_CONV = float(os.environ.get("TOWER_JEV_MIN_CONV", "2.5"))
LOG = os.environ.get("TOWER_JEV_LOG", os.path.expanduser("~/.bot-tower/jev_gate.jsonl"))

def ask_jev(state_text, timeout=45):
    """Return (choice, conviction, confidence, raw) or ('ERROR', 0, 0, reason)."""
    if not OPENROUTER_KEY:
        return ("ERROR", 0.0, 0.0, "no OPENROUTER_API_KEY")
    body = {
        "model": MODEL,
        "state": state_text,
        "questions": {
            "signal": {"type": "choice", "instructions":
                "You are the order-approval gatekeeper on a paper trading desk. "
                "ENDORSE only if the state supports this specific order now; "
                "VETO if the tape, regime, or risk contradicts it.",
                "criteria": {"ENDORSE": "state supports placing this order now",
                             "VETO": "state contradicts the order; block it"}},
            "conviction": {"type": "score", "instructions":
                "0 = no basis, 5 = overwhelming evidence for this specific order",
                "criteria": ["lvl0", "lvl1", "lvl2", "lvl3", "lvl4"]},
        },
    }
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {OPENROUTER_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode())
    except Exception as ex:
        return ("ERROR", 0.0, 0.0, f"{type(ex).__name__}: {ex}")
    a = resp.get("answers", {})
    ch = (a.get("signal", {}).get("choice") or "ERROR").upper()
    conv = float(a.get("conviction", {}).get("score") or 0.0)
    conf = float(a.get("conviction", {}).get("confidence") or 0.0)
    return (ch, conv, conf, resp.get("usage", {}))

def check(bot, symbol, side, notional, state_text):
    """Gate one proposed order. Returns dict verdict: pass|veto|error."""
    ch, conv, conf, extra = ask_jev(state_text)
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "bot": bot, "symbol": symbol, "side": side, "notional": notional,
           "choice": ch, "conviction": conv, "confidence": conf,
           "min_conv": MIN_CONV, "usage": extra}
    verdict = "pass" if (ch == "ENDORSE" and conv >= MIN_CONV) else ("veto" if ch != "ERROR" else "error")
    rec["verdict"] = verdict
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass
    return rec

if __name__ == "__main__":
    if len(sys.argv) < 5:
        print("usage: jev_gate.py BOT SYMBOL SIDE NOTIONAL  (state on stdin)")
        sys.exit(2)
    state = sys.stdin.read()[:6000]
    r = check(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], state)
    print(json.dumps(r))
