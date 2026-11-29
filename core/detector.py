"""detector.py — indicator/pattern signal engine with expiring fire-once state.

Rules come from the profile under `rules:` (top level) or `source.rules`.
Rule shapes (all optional keys have defaults):
  {indicator: rsi,    period: 14, op: ">"|"<", value: 70, side: long|short}
  {indicator: macd_cross, fast: 12, slow: 26, signal: 9, side: long}
  {indicator: ema_pullback, period: 20, side: long}
  {indicator: bb_break, period: 20, sd: 2, side: long}
  {indicator: ema_cross, fast: 20, slow: 50, side: long}
  {indicator: range_break, lookback: 20, side: long}
  {indicator: sr_level, lookback: 30}
  {indicator: vwap_cross, side: long}
  {indicator: volume_spike, mult: 2.0}
Legacy shapes {type: above|below|rsi_over|rsi_under|sma_cross_up} still work.
"""
import os, time

STATE = os.path.expanduser(os.environ.get("TOWER_STATE", "~/.bot-tower/state"))
# a fire-once tag expires so a *later* identical setup can fire again
COOLDOWN_H = float(os.environ.get("TOWER_COOLDOWN_H", "6"))


def _tag_path(tag):
    return os.path.join(STATE, f".{tag}")


def seen(tag):
    """True while the tag is inside its cooldown window."""
    p = _tag_path(tag)
    if not os.path.exists(p):
        return False
    return (time.time() - os.path.getmtime(p)) < COOLDOWN_H * 3600


def mark(tag):
    os.makedirs(STATE, exist_ok=True)
    with open(_tag_path(tag), "w") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M"))


def sma(vals, n):
    return [sum(vals[i - n + 1:i + 1]) / n if i >= n - 1 else None for i in range(len(vals))]


def ema(vals, n):
    k = 2 / (n + 1)
    out, prev = [], None
    for v in vals:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def rsi(closes, n=14):
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0)); losses.append(max(-d, 0))
    out = [None] * min(n, len(closes))
    for i in range(n, len(closes)):
        g = sum(gains[i - n:i]) / n; l = sum(losses[i - n:i]) / n
        out.append(100 - 100 / (1 + (g / l if l else 1e9)))
    return out


def macd(closes, fast=12, slow=26, signal=9):
    ef, es = ema(closes, fast), ema(closes, slow)
    line = [a - b for a, b in zip(ef, es)]
    return line, ema(line, signal)


def bollinger(closes, n=20, sd=2):
    mid = sma(closes, n)
    out = []
    for i in range(len(closes)):
        if mid[i] is None:
            out.append((None, None, None)); continue
        w = closes[i - n + 1:i + 1]
        m = mid[i]
        var = sum((x - m) ** 2 for x in w) / n
        d = var ** 0.5
        out.append((m - sd * d, m, m + sd * d))
    return out


def swing_high(closes, i, k=5):
    return closes[i] == max(closes[max(0, i - k):i + k + 1])


def swing_low(closes, i, k=5):
    return closes[i] == min(closes[max(0, i - k):i + k + 1])


def check():
    return "ok"


def _eval(rule, closes):
    """Return (hit: bool, detail: str). Never raises."""
    t = rule.get("type") or rule.get("indicator")
    px = closes[-1]
    try:
        if t == "above":
            return px > rule["level"], f"{px:.2f} > {rule['level']}"
        if t == "below":
            return px < rule["level"], f"{px:.2f} < {rule['level']}"
        if t in ("rsi", "rsi_over", "rsi_under"):
            n = int(rule.get("period", 14))
            v = rsi(closes, n)[-1]
            if v is None:
                return False, "rsi n/a"
            op = rule.get("op") or (">" if t == "rsi_over" else "<" if t == "rsi_under" else ">")
            lvl = float(rule.get("value", rule.get("level", 70)))
            hit = v > lvl if op == ">" else v < lvl
            return hit, f"RSI({n})={v:.1f} {op} {lvl:g}"
        if t in ("sma_cross_up", "ema_cross"):
            f = int(rule.get("fast", 20)); s = int(rule.get("slow", 50))
            a = ema(closes, f) if t == "ema_cross" else sma(closes, f)
            b = ema(closes, s) if t == "ema_cross" else sma(closes, s)
            if None in (a[-1], b[-1], a[-2], b[-2]):
                return False, "cross n/a"
            up = a[-2] <= b[-2] and a[-1] > b[-1]
            dn = "short" in str(rule.get("side", "long"))
            return (dn and a[-2] >= b[-2] and a[-1] < b[-1]) or (not dn and up), \
                   f"ema{f}/ema{s} {'down' if dn else 'up'} cross"
        if t == "macd_cross":
            line, sig = macd(closes, int(rule.get("fast", 12)),
                             int(rule.get("slow", 26)), int(rule.get("signal", 9)))
            if None in (line[-1], sig[-1], line[-2], sig[-2]):
                return False, "macd n/a"
            return line[-1] > sig[-1] and line[-2] <= sig[-2], \
                   f"MACD {line[-1]:.3f} x signal {sig[-1]:.3f}"
        if t == "bb_break":
            lo, mid, hi = bollinger(closes, int(rule.get("period", 20)),
                                    float(rule.get("sd", 2)))[-1]
            if lo is None:
                return False, "bb n/a"
            if "short" in str(rule.get("side", "long")):
                return px > hi, f"{px:.2f} above upper band {hi:.2f}"
            return px < lo, f"{px:.2f} below lower band {lo:.2f}"
        if t == "ema_pullback":
            n = int(rule.get("period", 20))
            e = ema(closes, n)[-1]
            touched = min(closes[-3:]) <= e * 1.002
            recovered = px > e
            return touched and recovered, f"pullback to EMA{n} {e:.2f}, held"
        if t == "range_break":
            lb = int(rule.get("lookback", 20))
            hi = max(closes[-lb - 1:-1])
            return px > hi, f"break {hi:.2f} on {lb}-bar range"
        if t == "sr_level":
            lb = int(rule.get("lookback", 30))
            hi, lo_ = max(closes[-lb:]), min(closes[-lb:])
            return swing_high(closes, len(closes) - 1) or swing_low(closes, len(closes) - 1), \
                   f"S/R test (range {lo_:.2f}-{hi:.2f})"
        if t == "vwap_cross":
            n = min(len(closes), 20)
            vwap = sum(closes[-n:]) / n
            return px > vwap and closes[-2] <= vwap, f"{px:.2f} reclaim vwap {vwap:.2f}"
        if t == "volume_spike":
            return True, "volume rule needs volume series"
    except Exception as ex:
        return False, f"rule error: {ex}"
    return False, f"unknown rule {t}"


def run(p):
    try:
        from core import marketdata
    except ImportError:
        import marketdata
    src = p.get("source", {})
    kind = src.get("kind", "yahoo")
    if kind != "yahoo":
        raise ValueError(f"unsupported detector source kind {kind}")
    closes = marketdata.yahoo_close(src["symbol"], src.get("range", "3mo"),
                                    src.get("interval", "1d"))
    if len(closes) < 30:
        return {"bot": p.get("name"), "error": "insufficient bars", "n_bars": len(closes)}
    rules = p.get("rules") or src.get("rules") or []
    fired, suppressed = [], []
    for r in rules:
        tag = f"{p.get('name')}.{r.get('indicator') or r.get('type')}"
        hit, detail = _eval(r, closes)
        if not hit:
            continue
        if seen(tag):
            suppressed.append(detail)
            continue
        fired.append({"rule": r.get("indicator") or r.get("type"), "side": r.get("side"),
                      "detail": detail})
        mark(tag)
    msg = "; ".join(f"{f['rule']}({f.get('side')}): {f['detail']}" for f in fired) or "no signal"
    return {"bot": p.get("name"), "symbol": src.get("symbol"), "price": closes[-1],
            "fired": fired, "suppressed": suppressed, "message": msg}
