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


def claim(tag):
    """Atomic check-and-set: True only for the FIRST caller in this cooldown window.

    O_EXCL creation is atomic on POSIX, so two runs cannot both win the way
    seen()->mark() lets them. Stale tags are removed first so a later setup re-fires.
    """
    os.makedirs(STATE, exist_ok=True)
    p = _tag_path(tag)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) >= COOLDOWN_H * 3600:
        try:
            os.remove(p)
        except OSError:
            pass
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M"))
    return True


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
        if l == 0 and g == 0:
            out.append(50.0)          # zero volatility is neutral, not overbought
        elif l == 0:
            out.append(100.0)
        else:
            out.append(100 - 100 / (1 + g / l))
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


def donchian(closes, n=20):
    """(upper, lower) of the prior n bars, excluding the current one."""
    if len(closes) < n + 1:
        return (None, None)
    w = closes[-n - 1:-1]
    return (max(w), min(w))


def atr(closes, n=14):
    """True-range proxy from closes only (no OHLC): mean abs bar-to-bar move."""
    if len(closes) < n + 1:
        return None
    moves = [abs(closes[i] - closes[i - 1]) for i in range(len(closes) - n, len(closes))]
    return sum(moves) / n


def pct_rank(vals, v):
    """Percentile 0-100 of v within vals — used for 52w-high proximity."""
    if not vals:
        return None
    return 100.0 * sum(1 for x in vals if x <= v) / len(vals)


def swing_high(closes, i, k=5):
    return closes[i] == max(closes[max(0, i - k):i + k + 1])


def swing_low(closes, i, k=5):
    return closes[i] == min(closes[max(0, i - k):i + k + 1])


def check():
    return "ok"


def _eval(rule, closes):
    """Return (hit: bool, detail: str). Never raises.

    A rule may carry `if: {sma: 200, side: above|below}` as a regime gate. When the
    gate disagrees with the price the rule cannot fire, and the detail says so —
    that is what stops trend shorts firing into an uptrend (audit/b60.json: gating
    shorts to below the 200-SMA lifted rsi14 from 1.22 PF to ... and cut the losers).
    """
    hit, detail = _eval_raw(rule, closes)
    gate = rule.get("if")
    if not hit or not isinstance(gate, dict):
        return hit, detail
    n = int(gate.get("sma", 200))
    want = str(gate.get("side", "above"))
    try:
        ref = sma(closes, n)[-1]
    except Exception:
        ref = None
    if ref is None:
        return False, f"{detail} | blocked: {n}d SMA n/a ({len(closes)} bars)"
    px = closes[-1]
    ok = px > ref if want == "above" else px < ref
    if not ok:
        return False, f"{detail} | blocked: {px:.2f} not {want} {n}d SMA {ref:.2f}"
    return True, f"{detail} | {px:.2f} {want} {n}d SMA {ref:.2f}"


def _eval_raw(rule, closes):
    """Return (hit: bool, detail: str). Never raises — a bot must not die because a
    feed returned nothing, so a missing/empty series blocks rather than crashes."""
    if not closes:
        return False, "no price data"
    t = rule.get("type") or rule.get("indicator")
    px = closes[-1]
    try:
        if t == "above":
            return px > rule["level"], f"{px:.2f} > {rule['level']}"
        if t == "below":
            return px < rule["level"], f"{px:.2f} < {rule['level']}"
        if t in ("rsi", "rsi_over", "rsi_under"):
            n = int(rule.get("period", 14))
            series = rsi(closes, n)
            v = series[-1] if series else None
            if v is None:
                return False, f"rsi n/a ({len(closes)} bars < {n + 1})"
            op = rule.get("op") or (">" if t == "rsi_over" else "<" if t == "rsi_under" else ">")
            lvl = float(rule.get("value", rule.get("level", 70)))
            hit = v > lvl if op == ">" else v < lvl
            return hit, f"RSI({n})={v:.1f} {op} {lvl:g}"
        if t == "donchian_break":
            n = int(rule.get("period", 20))
            hi, lo = donchian(closes, n)
            if hi is None:
                return False, f"donchian n/a ({len(closes)} < {n + 1})"
            short = "short" in str(rule.get("side", "long"))
            return (px < lo, f"{px:.2f} < {n}d low {lo:.2f}") if short \
                else (px > hi, f"{px:.2f} > {n}d high {hi:.2f}")
        if t == "near_52w_high":
            """George & Hwang (2004): nearness to the 52w high dominates past
            returns and does NOT reverse long-run. Long side only — it is a
            distance-to-anchor, so the short version (far from high) is noise."""
            win = int(rule.get("lookback", 252))
            w = closes[-win:]
            if len(w) < 30:
                return False, f"52w n/a ({len(w)} bars)"
            hi = max(w)
            gap_pct = 100.0 * (px - hi) / hi
            allow = float(rule.get("within_pct", 5))
            return gap_pct >= -allow, f"{gap_pct:.1f}% from {win}d high (<= {allow:g}%)"
        if t == "gap_fade":
            """Gap fade: fade an opening gap beyond k*ATR. Gaps over-extend and
            partially revert intraday; short a big up-gap, long a big down-gap."""
            if len(closes) < 16:
                return False, "gap n/a"
            a = atr(closes, 14)
            if not a:
                return False, "gap n/a (zero atr)"
            gap = closes[-1] - closes[-2]
            k = float(rule.get("k", 1.0))
            short = "short" in str(rule.get("side", "long"))
            big_up = gap > k * a
            big_dn = gap < -k * a
            return (big_up, f"gap {gap:+.2f} > {k:g}xATR {a:.2f}") if short \
                else (big_dn, f"gap {gap:+.2f} < -{k:g}xATR {a:.2f}")
        if t == "atr_stop_trend":
            """Trend continuation with an ATR-sized move already in force: the
            documented trend edge is riding moves that persist, not predicting."""
            n = int(rule.get("period", 14))
            k = float(rule.get("k", 2.0))
            look = int(rule.get("look", 10))
            a = atr(closes, n)
            if not a or len(closes) < look + 1:
                return False, "atr trend n/a"
            move = closes[-1] - closes[-look - 1]
            short = "short" in str(rule.get("side", "long"))
            return (move < -k * a, f"{look}d move {move:+.2f} < -{k:g}xATR {a:.2f}") if short \
                else (move > k * a, f"{look}d move {move:+.2f} > {k:g}xATR {a:.2f}")
        if t == "rsi_regime":
            """RSI(2) dip WITH the 200-day trend — the safest mean-reversion form.
            Long only: the documented bounce needs an uptrend underneath it."""
            n = int(rule.get("period", 2))
            lvl = float(rule.get("value", 10))
            trend = int(rule.get("trend", 200))
            if len(closes) < trend + 1:
                return False, f"regime n/a ({len(closes)} < {trend + 1})"
            if px < sum(closes[-trend:]) / trend:
                return False, f"below {trend}d MA — no long"
            v = rsi(closes, n)
            v = v[-1] if v else None
            if v is None:
                return False, "rsi n/a"
            return v < lvl, f"uptrend + RSI({n})={v:.1f} < {lvl:g}"
        if t == "macd_cross":
            f = int(rule.get("fast", 20)); s = int(rule.get("slow", 50))
            a = ema(closes, f) if t == "ema_cross" else sma(closes, f)
            b = ema(closes, s) if t == "ema_cross" else sma(closes, s)
            if None in (a[-1], b[-1], a[-2], b[-2]):
                return False, "cross n/a"
            up = a[-2] <= b[-2] and a[-1] > b[-1]
            dn = "short" in str(rule.get("side", "long"))
            return (dn and a[-2] >= b[-2] and a[-1] < b[-1]) or (not dn and up), \
                   f"ema{f}/ema{s} {'down' if dn else 'up'} cross"
        if t in ("sma_cross_up", "ema_cross"):
            f = int(rule.get("fast", 20)); s = int(rule.get("slow", 50))
            a = ema(closes, f) if t == "ema_cross" else sma(closes, f)
            b = ema(closes, s) if t == "ema_cross" else sma(closes, s)
        if t == "macd_cross":
            line, sig = macd(closes, int(rule.get("fast", 12)),
                             int(rule.get("slow", 26)), int(rule.get("signal", 9)))
            if None in (line[-1], sig[-1], line[-2], sig[-2]):
                return False, "macd n/a"
            if "short" in str(rule.get("side", "long")):
                return line[-1] < sig[-1] and line[-2] >= sig[-2], \
                       f"MACD {line[-1]:.3f} x under signal {sig[-1]:.3f}"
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
            if e is None:
                return False, "ema n/a"
            if "short" in str(rule.get("side", "long")):
                touched = max(closes[-3:]) >= e * 0.998
                return touched and px < e, f"rally into EMA{n} {e:.2f}, rejected"
            touched = min(closes[-3:]) <= e * 1.002
            return touched and px > e, f"pullback to EMA{n} {e:.2f}, held"
        if t == "range_break":
            lb = int(rule.get("lookback", 20))
            if "short" in str(rule.get("side", "long")):
                lo_ = min(closes[-lb - 1:-1])
                return px < lo_, f"break below {lo_:.2f} on {lb}-bar range"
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
    return False, f"UNKNOWN RULE {t}"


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
        tag = f"{p.get('name')}.{src.get('symbol') or '-'}.{r.get('indicator') or r.get('type')}"
        hit, detail = _eval(r, closes)
        if not hit:
            continue
        if not claim(tag):          # atomic: only one concurrent run can win this tag
            suppressed.append(detail)
            continue
        fired.append({"rule": r.get("indicator") or r.get("type"), "side": r.get("side"),
                      "detail": detail})
    msg = "; ".join(f"{f['rule']}({f.get('side')}): {f['detail']}" for f in fired) or "no signal"
    return {"bot": p.get("name"), "symbol": src.get("symbol"), "price": closes[-1],
            "fired": fired, "suppressed": suppressed, "message": msg}
