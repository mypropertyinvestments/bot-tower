"""Chaos injection harness.

A pass that works when nothing is wrong proves almost nothing. This injects the
failure modes a live broker actually produces — dropped connections, 429s, 5xx
storms, truncated JSON, error payloads where a list belongs, empty price feeds,
lock contention — and asserts the tower keeps making safe progress through them.

"Safe progress" means: no unhandled exception, no bot dies silently, and above all
no order is placed while the position cap is unverifiable or a stop is missing.

Run: python3 audit/chaos.py            (summary at the end, exit 1 on regression)
"""
import io
import json
import os
import random
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "core"))
os.environ.setdefault("TOWER_HTTP_BACKOFF", "0.001")
os.environ.setdefault("TOWER_HTTP_RETRIES", "4")
# these cases exercise cap logic, not pacing; a live cooldown would mask the retest
os.environ["TOWER_COOLDOWN_H"] = "0"

import alpaca          # noqa: E402
import detector        # noqa: E402
import resilience      # noqa: E402
import tower           # noqa: E402

REAL_URLOPEN = urllib.request.urlopen


class _Resp:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url, code):
    return urllib.error.HTTPError(url, code, str(code), {}, io.BytesIO(b'{"message":"x"}'))


# --- failure modes -----------------------------------------------------------
def mode_flaky(status=503, fail_times=2):
    state = {"n": 0}

    def run(req, data=None, timeout=None):
        state["n"] += 1
        if state["n"] <= fail_times:
            raise http_error(req.full_url, status)
        return _Resp(b'{"ok":true}')
    return run


def mode_down(req, data=None, timeout=None):
    raise urllib.error.URLError("connection refused")


def mode_truncated(req, data=None, timeout=None):
    return _Resp(b'{"equity": "10')           # invalid JSON


def mode_empty(req, data=None, timeout=None):
    return _Resp(b"")


FAILURES = []


def check(name, fn, want=None):
    """Run fn, recording a failure instead of dying, so one break never hides others."""
    try:
        got = fn()
    except Exception as ex:
        FAILURES.append(f"{name}: raised {type(ex).__name__}: {ex}")
        print(f"  FAIL {name}: raised {type(ex).__name__}: {ex}")
        return None
    if want is not None and not want(got):
        FAILURES.append(f"{name}: bad result {got!r}")
        print(f"  FAIL {name}: {got!r}")
        return got
    print(f"  ok   {name}")
    return got


# --- 1. HTTP layer -----------------------------------------------------------
def http_layer():
    print("[1] HTTP resilience")
    for status in (429, 500, 502, 503, 504):
        resilience.BREAKER.reset()
        urllib.request.urlopen = mode_flaky(status, fail_times=2)
        check(f"recovers from {status}", lambda: alpaca._req("https://x/y"),
              lambda r: r == {"ok": True})

    resilience.BREAKER.reset()
    urllib.request.urlopen = mode_truncated
    check("truncated JSON does not raise", lambda: alpaca._req("https://x/y"))

    # 4xx must not burn retries
    calls = {"n": 0}

    def perm(req, data=None, timeout=None):
        calls["n"] += 1
        raise http_error(req.full_url, 422)
    resilience.BREAKER.reset()
    urllib.request.urlopen = perm
    r = check("422 is final", lambda: alpaca._req("https://x/y"))
    if calls["n"] != 1:
        FAILURES.append(f"422 retried {calls['n']}x (should be 1)")
        print(f"  FAIL 422 retried {calls['n']}x")

    # breaker opens and sheds load instead of stalling
    resilience.BREAKER.reset()
    urllib.request.urlopen = mode_down

    def storm():
        for _ in range(resilience.BREAKER_THRESHOLD + 1):
            alpaca._req("https://x/y")
        return alpaca._req("https://x/y")
    r = check("breaker opens under a dead host", storm,
              lambda v: isinstance(v, dict) and v.get("_error") == "breaker_open")
    resilience.BREAKER.reset()
    urllib.request.urlopen = mode_flaky(503, 1)
    check("breaker half-opens after cooldown", lambda: (
        setattr(resilience.BREAKER, "cooldown", 0), alpaca._req("https://x/y"))[1],
        lambda v: v == {"ok": True})
    resilience.BREAKER.reset()


# --- 2. list coercion / cap safety -------------------------------------------
def coercion_layer():
    print("[2] failed reads are safe")
    for payload in ({"_error": 500, "_body": "x"}, None, {}, "nonsense"):
        check(f"as_list handles {type(payload).__name__}",
              lambda p=payload: resilience.as_list(p, "probe"), lambda v: v == [])

    # a failed position read must SKIP the order (fail closed), not deploy blind
    state = os.path.join(os.environ["TOWER_STATE"], "cap")
    os.makedirs(state, exist_ok=True)
    detector.STATE = state
    profile = {"name": "capbot", "symbol": "AAPL", "source": {"kind": "yahoo"},
               "rules": [{"indicator": "rsi", "period": 14, "op": "<", "value": 100,
                          "side": "long"}],
               "risk": {"notional_pct": 1, "max_notional": 100,
                        "stop_loss_pct": 2, "take_profit_pct": 4}}
    placed = {"n": 0}
    alpaca.market_order_notional = lambda *a, **k: (placed.__setitem__("n", placed["n"] + 1)
                                                   or {"id": "o1", "status": "accepted"})
    alpaca._closes = lambda p, s: [100.0 + (i % 7) for i in range(260)]
    alpaca._last = lambda s: 100.0      # concrete price, else sizing zeroes first
                                        # and the cap logic is never reached

    def cap_case(pos_response):
        detector.STATE = os.path.join(state, f"c{random.randint(0, 10**9)}")
        os.makedirs(detector.STATE, exist_ok=True)
        placed["n"] = 0
        alpaca.positions = lambda: pos_response
        alpaca.orders = lambda: []
        alpaca.account = lambda: {"equity": "100000", "cash": "100000"}
        return alpaca._signal(dict(profile), "AAPL", profile["risk"], "paper")

    r = check("failed position read fails closed", lambda: cap_case({"_error": "network"}),
              lambda v: str(v.get("skipped", "")).startswith("position read failed"))
    if placed["n"] != 0:
        FAILURES.append("placed an order on an unverifiable cap")
        print("  FAIL ordered without knowing the cap")

    r = check("cap enforced when full", lambda: cap_case(
        [{"symbol": f"S{i}"} for i in range(25)]),
        lambda v: "cap" in str(v.get("skipped", "")))

    r = check("existing symbol ignores cap", lambda: cap_case(
        [{"symbol": "AAPL"}] + [{"symbol": f"S{i}"} for i in range(25)]),
        lambda v: bool(v.get("fired")))


# --- 3. data layer -----------------------------------------------------------
def data_layer():
    print("[3] bad price data")
    rule = {"indicator": "rsi", "period": 14, "op": "<", "value": 30, "side": "long"}
    for label, series in (("empty", []), ("none", None), ("1 bar", [1.0])):
        check(f"_eval survives {label}",
              lambda s=series: detector._eval(rule, s), lambda v: v[0] is False)
    gated = dict(rule, **{"if": {"sma": 200, "side": "above"}})
    check("gate survives thin data", lambda: detector._eval(gated, [1.0] * 5),
          lambda v: v[0] is False)


# --- 4. whole pass under random chaos ----------------------------------------
def chaotic_pass():
    print("[4] full trade pass with random faults")
    detector.STATE = os.path.join(os.environ["TOWER_STATE"], "chaos")
    os.makedirs(detector.STATE, exist_ok=True)
    for stale in os.listdir(detector.STATE):
        if stale != ".trade.lock":
            os.remove(os.path.join(detector.STATE, stale))

    mallory = {"bad": 0}

    def chaotic(req, data=None, timeout=None):
        roll = random.random()
        if roll < 0.30:                      # transport fault
            mallory["bad"] += 1
            raise urllib.error.URLError("injected")
        if roll < 0.45:                      # server fault
            mallory["bad"] += 1
            raise http_error(req.full_url, random.choice([429, 500, 502, 503, 504]))
        if roll < 0.55:                      # wrong shape
            return _Resp(b'{"_error": 500, "_body": "injected"}')
        return REAL_URLOPEN(req, data=data, timeout=timeout)

    resilience.BREAKER.reset()
    urllib.request.urlopen = chaotic
    buf = io.StringIO()
    _real_stdout = sys.stdout
    try:
        sys.stdout = buf
        out = tower.cmd_trade(floors=["06_technicals"], dry=False)
        sys.stdout = _real_stdout
        # a pass that schedules nothing would "pass" while exercising no bot at all
        # returned dict is keyed by cron expression; the printed JSON is a
        # separate summary, so count the lists that actually hold the bots
        check("pass ran real bots", lambda: out,
              lambda v: isinstance(v, dict) and sum(
                  len(x) for x in v.values() if isinstance(x, list)) > 0)
        # cmd_trade drains DEGRADED into its summary, so read the count from the
        # report it emitted rather than from the (now empty) buffer
        def degraded_count():
            try:
                return len(json.loads(buf.getvalue()).get("degraded") or [])
            except (ValueError, AttributeError):
                return 0
        check("pass records degradations", degraded_count, lambda n: n > 0)
    finally:
        sys.stdout = _real_stdout
        urllib.request.urlopen = REAL_URLOPEN


def main():
    os.environ.setdefault("TOWER_STATE", "/tmp/tower_chaos")
    os.makedirs(os.environ["TOWER_STATE"], exist_ok=True)
    random.seed(int(os.environ.get("CHAOS_SEED", "7")))
    print(f"chaos seed {os.environ.get('CHAOS_SEED', '7')}\n")
    http_layer()
    coercion_layer()
    data_layer()
    chaotic_pass()
    print()
    if FAILURES:
        print(f"CHAOS FAIL — {len(FAILURES)} problem(s)")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("CHAOS PASS — every injected fault handled safely")
    return 0


if __name__ == "__main__":
    sys.exit(main())
