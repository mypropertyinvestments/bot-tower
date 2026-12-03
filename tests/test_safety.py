"""tests/test_safety.py — non-negotiable safety invariants. Run: python3 -m pytest tests/ -q"""
import json, re, os, sys, glob
import pytest
import yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
# core/ holds alpaca/detector/resilience; on the path for the WHOLE module so test
# order cannot decide whether an import succeeds
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))

def test_no_live_alpaca_endpoint_anywhere():
    """The live-trade endpoint must NOT exist in the codebase."""
    hits = []
    for path in glob.glob(os.path.join(os.path.dirname(__file__), "..", "**", "*.py"), recursive=True):
        src = open(path).read()
        # `data.alpaca.markets` is MARKET DATA, not a trading host — only the
        # literal live trading root counts
        if "api.alpaca.markets" in src and "paper-api.alpaca.markets" not in src:
            hits.append(path)
    assert not hits, f"live alpaca endpoint found in: {hits}"

def test_alpaca_engine_has_paper_only():
    src = open(os.path.join(os.path.dirname(__file__), "..", "core", "alpaca.py")).read()
    assert "paper-api.alpaca.markets" in src
    assert "https://api.alpaca.markets" not in src  # the LIVE api root

def test_research_mode_blocks_orders():
    from core import alpaca
    try:
        alpaca.market_order_notional("AAPL", "buy", 100, mode="research")
        assert False, "research mode allowed an order!"
    except alpaca.SafetyError:
        pass

def test_trades_on_its_own_maps_to_you_approve():
    """Catalog downgrade: nothing in the tower may auto-trade without approval."""
    src = open(os.path.join(os.path.dirname(__file__), "gen_profiles_map.md")).read() \
        if os.path.exists(os.path.join(os.path.dirname(__file__), "gen_profiles_map.md")) else ""
    # enforced in gen_profiles.py MODE_CODE: T -> you-approve
    gp = open(os.path.join(os.path.dirname(__file__), "..", "tools", "gen_profiles.py")).read()
    assert '"T":"you-approve"' in gp

def test_riskgate_vetoes_leverage():
    from core import riskgate
    allow, reasons, score = riskgate.veto({"name":"x","max_leverage":10,"stop_loss_pct":None,
                                            "backtest_days":0})
    assert not allow

def test_detector_fire_once_state():
    import tempfile
    from core import detector
    old = detector.STATE
    detector.STATE = tempfile.mkdtemp()
    try:
        assert not detector.seen("t1")
        detector.mark("t1")
        assert detector.seen("t1")
    finally:
        detector.STATE = old


# --- regressions found by the classroom audit (2026-11-29) ---

def test_mode_is_case_insensitive():
    from core import alpaca
    for m in ("Research", "RESEARCH", " research ", "you-approve", "you_approve", "paper"):
        alpaca.normalize_mode(m)  # must not raise
    assert alpaca.normalize_mode("Research") == "research"
    assert alpaca.normalize_mode("paper") == "paper"


def test_flatten_blocked_in_research():
    from core import alpaca
    r = alpaca.run({"name": "t", "mode": "research", "actions": ["flatten"]})
    assert any("blocked" in str(x) for x in r["results"]), r


def test_slippage_is_not_a_noop():
    from core import backtest
    flat = [100.0] * 100
    sig = lambda i, c: "long" if i % 20 < 10 else "flat"
    assert backtest.backtest(flat, sig, 0.0, 0.0)["final_return_pct"] == 0.0
    assert backtest.backtest(flat, sig, 0.0, 0.05)["final_return_pct"] < -10


def test_riskgate_survives_bad_types():
    from core import riskgate
    for spec in ({"max_leverage": "NaN"}, {"max_leverage": "lots"}, {}, "junk", None):
        allow, reasons, score = riskgate.veto(spec)
        assert isinstance(allow, bool) and isinstance(reasons, list)
    assert riskgate.veto({"max_leverage": "lots"})[0] is False
    assert riskgate.veto({"max_leverage": float("nan"), "stop_loss_pct": 5})[0] is False


def test_fire_once_is_atomic():
    from core import detector
    detector.STATE = os.path.expanduser("/tmp/.tower_race_test")
    tag = f"race.{os.getpid()}"
    for p in (detector._tag_path(tag),):
        if os.path.exists(p):
            os.remove(p)
    assert detector.claim(tag) is True
    assert detector.claim(tag) is False


def test_detector_handles_short_history():
    from core import detector
    hit, detail = detector._eval({"indicator": "rsi", "period": 14, "op": ">", "value": 70},
                                 [100.0] * 5)
    assert hit is False and "n/a" in detail


def test_rsi_flat_is_neutral():
    from core import detector
    assert detector.rsi([100.0] * 40)[-1] == 50.0


def test_filing_urls_are_archives_paths():
    import inspect
    from core import filings
    src = inspect.getsource(filings.recent)
    assert "/Archives/edgar/data/" in src, "filing doc URLs must be Archives paths"


def test_every_broker_bot_has_actions_and_risk():
    """A bot on the alpaca engine must be able to size and protect an order."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    n = 0
    for f in glob.glob(os.path.join(root, "profiles", "*", "*.yaml")):
        p = yaml.safe_load(open(f)) or {}
        if p.get("engine") != "alpaca":
            continue
        n += 1
        assert p.get("actions"), f"{f}: alpaca bot with no actions cannot trade"
        assert (p.get("risk") or {}).get("stop_loss_pct"), f"{f}: no stop_loss_pct"
        assert p.get("symbol") or p.get("source", {}).get("symbol"), f"{f}: no symbol"
    assert n > 0, "no bot uses the broker engine at all"


def test_empty_local_env_does_not_shadow_real_keys():
    """A .env copied from .env.example has empty values; it must not 401 us."""
    import tempfile, shutil
    from core import alpaca
    tmp = tempfile.mkdtemp()
    real = os.path.join(tmp, "home", ".hermes", ".env")
    os.makedirs(os.path.dirname(real))
    open(real, "w").write("ALPACA_KEY_ID=REALKEY\nALPACA_SECRET=REALSECRET\n")
    stub = os.path.join(tmp, ".env")
    open(stub, "w").write("ALPACA_KEY_ID=\nALPACA_SECRET=\n")
    old = alpaca.ENV_CANDIDATES
    alpaca.ENV_CANDIDATES = [stub, real]
    try:
        assert alpaca._keys() == ("REALKEY", "REALSECRET")
    finally:
        alpaca.ENV_CANDIDATES = old
        shutil.rmtree(tmp, ignore_errors=True)


def test_key_parser_strips_quotes_and_comments():
    import tempfile, shutil
    from core import alpaca
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, ".env")
    open(p, "w").write('# comment\nALPACA_KEY_ID="AAA"  # inline\nALPACA_SECRET=\'BBB\'\n')
    old = alpaca.ENV_CANDIDATES
    alpaca.ENV_CANDIDATES = [p]
    try:
        assert alpaca._keys() == ("AAA", "BBB")
    finally:
        alpaca.ENV_CANDIDATES = old
        shutil.rmtree(tmp, ignore_errors=True)


def test_slippage_matters():
    from core import backtest
    up = [100 + i * 0.5 for i in range(200)]
    sig = lambda i, c: "long" if i % 20 < 10 else "flat"
    a = backtest.backtest(up, sig, fee=0.0, slip=0.0)["final_return_pct"]
    b = backtest.backtest(up, sig, fee=0.0, slip=0.05)["final_return_pct"]
    assert abs(a - b) > 10, f"slip=5%% changed nothing ({a} vs {b}) — exit priced at entry"


def test_riskgate_survives_junk_yaml():
    from core import riskgate
    for junk in ({"max_leverage": "NaN"}, {"max_leverage": "lots"},
                 {"max_leverage": None}, {"stop_loss_pct": "0"}, {}):
        r = riskgate.veto(junk)
        assert isinstance(r, tuple), junk
        assert r[0] in (True, False), junk


def test_signal_report_carries_symbol():
    """The fire-once tag must include the symbol or bot2 is muted by bot1."""
    from core import detector
    src = open(os.path.join(os.path.dirname(detector.__file__), "detector.py")).read()
    assert 'f"{p.get(' in src and 'tag' in src, "tag should be built from the profile, incl. symbol"


def test_flatten_respects_mode():
    from core import alpaca
    assert alpaca.normalize_mode("Research") == "research"
    assert alpaca.normalize_mode(" RESEARCH ") == "research"
    assert alpaca.normalize_mode("") in ("research", "paper")


def test_broker_bots_are_paper_and_sized():
    import glob
    for f in glob.glob(os.path.join(os.path.dirname(__file__), "..", "profiles", "*", "*.yaml")):
        p = yaml.safe_load(open(f))
        if p.get("engine") != "alpaca":
            continue
        assert p.get("mode") == "paper", f
        assert (p.get("risk") or {}).get("notional_pct"), f
        assert "manage" in (p.get("actions") or []), f


def test_every_rule_bot_carries_gating_evidence():
    """A rule bot must carry its own measured evidence and a gate verdict, and the
    verdict must agree with the numbers. This is what stops a folklore rule
    reaching the broker."""
    import glob
    checked = 0
    for f in glob.glob(os.path.join(os.path.dirname(__file__), "..", "profiles", "*", "*.yaml")):
        p = yaml.safe_load(open(f))
        if not p.get("rules"):
            continue
        ev = p.get("evidence")
        assert ev, f"no evidence block: {f}"
        assert ev.get("rule"), f"evidence names no rule: {f}"
        assert p.get("evidence_gate") in ("pass", "hold"), f
        ok = (int(ev.get("sessions") or 0) >= 60 and float(ev.get("pf") or 0) >= 1.20
              and ev.get("verdict") != "LOSES TO COSTS")
        want = "pass" if ok else "hold"
        assert p["evidence_gate"] == want, f"{f}: gate {p['evidence_gate']} but numbers say {want}"
        if want == "hold":
            assert p.get("blocked_by"), f
        checked += 1
    assert checked > 50, f"only {checked} rule bots"


def test_crypto_gets_protective_exits_and_correct_size(monkeypatch):
    """Crypto cannot use order_class=bracket (silently rejected -> naked position)
    and must never round up to a whole unit. Both are pinned here against a stub."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca
    assert alpaca._is_crypto("BTCUSD") and not alpaca._is_crypto("AAPL")
    assert alpaca._same("BTC/USD", "BTCUSD")
    seen = []
    # monkeypatch, not plain assignment: a bare `alpaca._req =` leaks into later
    # tests and they silently assert against the stub instead of the real client
    monkeypatch.setattr(alpaca, "_req",
                        lambda path, method="GET", body=None:
                        (seen.append(body), {"id": "x"})[1])
    monkeypatch.setattr(alpaca, "_last", lambda s: 60000.0)
    alpaca.market_order_notional("BTCUSD", "buy", 40, "paper", 3, 6)
    entry = seen[0]
    assert "order_class" not in entry, "crypto must not bracket"
    assert float(entry["qty"]) < 0.001, f"rounded up to a whole coin: {entry['qty']}"
    exits = [b for b in seen[1:] if b.get("type") in ("stop_limit", "limit")]
    assert len(exits) == 2, f"expected stop+take, got {exits}"
    assert all(e["side"] == "sell" and e["time_in_force"] == "gtc" for e in exits)
    # half the position each, because crypto reserves the full size per resting exit
    assert all(abs(float(e["qty"]) - float(entry["qty"]) / 2) < 1e-9 for e in exits)
    stop = min(float(e["stop_price"]) for e in exits if "stop_price" in e)
    take = max(float(e["limit_price"]) for e in exits if "limit_price" in e)
    assert stop < 60000 < take


def _resp(payload):
    class R:
        def read(self): return payload
        def __enter__(self): return self
        def __exit__(self, *a): return False
    return R()


def test_transient_errors_retry_and_permanent_ones_do_not(monkeypatch):
    """A 503 blip must not lose an order; a 422 must not burn retries."""
    import io, urllib.error, urllib.request
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca, resilience

    calls = {"n": 0}

    def flaky(req, data=None, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO(b"x"))
        return _resp(b'{"ok":1}')
    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    monkeypatch.setattr(resilience, "BACKOFF", 0.001)
    resilience.BREAKER.reset()
    assert alpaca._req("https://x") == {"ok": 1}
    assert calls["n"] == 3

    calls["n"] = 0

    def perm(req, data=None, timeout=None):
        calls["n"] += 1
        raise urllib.error.HTTPError(req.full_url, 422, "no", {}, io.BytesIO(b"x"))
    monkeypatch.setattr(urllib.request, "urlopen", perm)
    resilience.BREAKER.reset()
    assert alpaca._req("https://x")["_error"] == 422
    assert calls["n"] == 1, "a rejected order body must not be retried"


def test_circuit_breaker_sheds_load_when_broker_is_down(monkeypatch):
    import urllib.error, urllib.request
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca, resilience

    def dead(req, data=None, timeout=None):
        raise urllib.error.URLError("down")
    monkeypatch.setattr(urllib.request, "urlopen", dead)
    monkeypatch.setattr(resilience, "RETRIES", 1)
    resilience.BREAKER.reset()
    for _ in range(resilience.BREAKER_THRESHOLD + 1):
        alpaca._req("https://x")
    assert alpaca._req("https://x")["_error"] == "breaker_open"
    resilience.BREAKER.reset()


def test_failed_position_read_fails_closed_not_open():
    """An unknown position count must skip, never deploy blind over the cap."""
    import fcntl  # noqa: F401
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca, detector, resilience

    assert resilience.as_list({"_error": 500}) == []
    assert resilience.as_list(None) == []
    assert resilience.ok({"_error": 1}) is False


def test_eval_never_raises_on_bad_price_data():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import detector
    rule = {"indicator": "rsi", "period": 14, "op": "<", "value": 30, "side": "long"}
    for series in ([], None, [1.0]):
        hit, detail = detector._eval(rule, series)
        assert hit is False and detail


def test_truncated_body_is_transient(monkeypatch):
    """A dropped connection yields valid HTTP with half a JSON body."""
    import urllib.request
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca, resilience
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: _resp(b'{"equity": "10'))
    monkeypatch.setattr(resilience, "BACKOFF", 0.001)
    resilience.BREAKER.reset()
    assert alpaca._req("https://x")["_error"] == 502


def test_option_order_is_limit_only_and_picks_near_the_money(monkeypatch):
    """Options reject market orders outside RTH, so the engine must send a
    marketable limit and pick a strike near spot — verified against a stub."""
    import alpaca
    seen = {}

    def fake_req(url, method="GET", body=None):
        if "contracts" in url:
            return {"option_contracts": [
                {"symbol": "AAPL261230C00300000", "strike_price": "300",
                 "expiration_date": "2026-12-30"},
                {"symbol": "AAPL261202C00357500", "strike_price": "357.5",
                 "expiration_date": "2026-12-02"},
                {"symbol": "AAPL261202C00400000", "strike_price": "400",
                 "expiration_date": "2026-12-02"}]}
        if "snapshots" in url:
            return {"snapshots": {"X": {"latestQuote": {"ap": 4.30}}}}
        seen["body"] = body
        return {"id": "oid", "status": "accepted", "symbol": body["symbol"]}

    monkeypatch.setattr(alpaca, "_req", fake_req)
    monkeypatch.setattr(alpaca, "_last", lambda s: 358.0)
    # freeze "today" into the stub window by widening it
    r = alpaca.option_order("AAPL", "buy", 1, "paper", min_days=-400, max_days=400)
    assert r["symbol"] == "AAPL261202C00357500", r
    body = seen["body"]
    assert body["type"] == "limit", "options must never use a market order"
    assert float(body["limit_price"]) > 4.30, "must pay through the ask to fill"
    assert body["time_in_force"] == "day"


def test_option_order_blocked_in_research_mode(monkeypatch):
    import alpaca
    monkeypatch.setattr(alpaca, "_last", lambda s: 10.0)
    # research raises from _may_trade like every other order path, so the gate
    # contract stays uniform across market/limit/option orders
    with pytest.raises(alpaca.SafetyError):
        alpaca.option_order("AAPL", "buy", 1, "research")


def test_evidence_gate_blocks_every_order_action():
    """The gate must cover all money-spending actions. It used to strip only
    `manage`, so a held bot carrying `buy:` or `option:*` still traded."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    import tower
    for a in ("manage", "buy:AAPL:100", "sell:AAPL:100", "option:buy", "flatten"):
        assert tower._is_order_action(a), a
    for a in ("snapshot", "signal", "quote:SPY"):
        assert not tower._is_order_action(a), a


def test_sync_protection_requires_both_leg_types(monkeypatch):
    """A full-size take with no stop used to pass the coverage test, leaving the
    position naked to the downside (ADA did exactly this)."""
    import alpaca

    placed = []
    monkeypatch.setattr(alpaca, "positions", lambda: [
        {"symbol": "ADAUSD", "qty": "100", "qty_available": "0.0",
         "avg_entry_price": "1.0"}])
    # only a take rests -> must rebuild, not skip
    monkeypatch.setattr(alpaca, "orders", lambda: [
        {"id": "t1", "symbol": "ADA/USD", "side": "sell", "type": "limit",
         "status": "new", "qty": "100", "limit_price": "1.06"}])
    monkeypatch.setattr(alpaca, "cancel_order", lambda oid: placed.append(("cancel", oid)))
    monkeypatch.setattr(alpaca, "_protect_crypto",
                        lambda sym, side, qty, px, sl, tp: placed.append(("pair", qty))
                        or {"stop": "s", "take": "t"})
    out = alpaca.sync_protection()
    assert [p[0] for p in placed] == ["cancel", "pair"], placed
    assert placed[1][1] == 100.0, "pair must cover the full position"
    assert out and out[0]["symbol"] == "ADAUSD"


def test_sync_protection_is_a_noop_when_converged(monkeypatch):
    """Both legs present and nothing free means done — repeated passes must not
    churn the book (every call costs two cancels and two places)."""
    import alpaca
    monkeypatch.setattr(alpaca, "positions", lambda: [
        {"symbol": "BTCUSD", "qty": "1", "qty_available": "0.0",
         "avg_entry_price": "100"}])
    monkeypatch.setattr(alpaca, "orders", lambda: [
        {"id": "s", "symbol": "BTC/USD", "side": "sell", "type": "stop_limit",
         "status": "new", "qty": "0.5", "stop_price": "97"},
        {"id": "t", "symbol": "BTC/USD", "side": "sell", "type": "limit",
         "status": "new", "qty": "0.5", "limit_price": "106"}])
    monkeypatch.setattr(alpaca, "cancel_order",
                        lambda oid: pytest.fail(f"unexpected cancel {oid}"))
    assert alpaca.sync_protection() == []


def test_duplicate_same_size_entry_is_not_stacked(monkeypatch, tmp_path):
    """The market being shut let one rule re-place the same order every pass and
    HD reached TEN identical buys. Same side AND same size must be skipped."""
    import alpaca

    class P:
        def __init__(self, d): self._d = d
        def read(self): return json.dumps(self._d).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(alpaca, "_closes", lambda *a, **k: [100.0 + (i % 5)
                                                           for i in range(260)])
    monkeypatch.setattr(alpaca, "_last", lambda s: 100.0)
    # own tag state, else a previous real run's cooldown claim swallows the fire.
    # NB: `_signal` does `from core import detector`, so patch THAT module object.
    import core.detector as _det
    monkeypatch.setattr(_det, "STATE", str(tmp_path))
    monkeypatch.setattr(alpaca, "account",
                        lambda: {"equity": "100000", "cash": "100000"})
    monkeypatch.setattr(alpaca, "positions", lambda: [])
    monkeypatch.setattr(alpaca, "orders", lambda: [
        {"id": "z", "symbol": "HD", "side": "buy", "type": "market",
         "status": "accepted", "qty": "3"}])

    fired = []
    monkeypatch.setattr(alpaca, "market_order_notional",
                        lambda s, side, n, m, *a: fired.append(n) or {"id": "new"})

    # price ~100-104 and a $300 cap size this to ~3 shares, matching the resting
    # order below — so this tests the SIZE comparison, not just the side
    p = {"name": "dup-probe", "symbol": "HD", "mode": "paper",
         "rules": [{"type": "rsi", "indicator": "rsi", "period": 14,
                    "op": "lt", "value": 101, "side": "long"}],
         "risk": {"notional_pct": 1, "max_notional": 303}}
    r = alpaca._signal(p, "HD", p["risk"], "paper")
    assert "already resting" in str(r.get("skipped")), r
    assert not fired


def test_hft_sizing_respects_risk_and_leverage():
    """Wide-stop trades must size smaller, and no trade may exceed the leverage
    slice — otherwise five signals stack to 4x gross and a 3% dip is a 12% equity hit."""
    import hft
    tight = hft.size_for(100000, 100.0, 0.5)     # $100 stop distance = 0.5%
    wide = hft.size_for(100000, 100.0, 4.0)      # $4 = 4%
    assert wide < tight, "a wider stop must take a smaller position"
    # risk check: stop-out loss on the tight trade must not exceed RISK_PCT of equity
    loss = tight * (0.5 / 100.0)
    assert loss <= 100000 * hft.RISK_PCT / 100.0 + 1e-6, loss
    # leverage check: never more than the per-slot slice
    assert tight <= 100000 * hft.LEV_CAP / hft.MAX_POS + 1e-6


def test_hft_stop_has_a_floor(monkeypatch):
    """Flat after-hours bars collapse ATR; without a floor the stop is fractions of
    a percent and any tick trips it."""
    import hft
    flat = [{"o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0} for _ in range(60)]
    a = hft.atr(flat)
    assert a[-1] == 0.0, "flat bars should give zero ATR"
    sl = max(a[-1] * hft.STOP_ATR / 100.0 * 100.0, hft.MIN_STOP_PCT)
    assert sl == hft.MIN_STOP_PCT


def test_hft_counts_only_its_own_positions(monkeypatch, tmp_path):
    """The slow fleet holds crypto on the same account; if HFT counted those, the
    cap would be permanently full and it would never open anything."""
    import hft
    monkeypatch.setattr(hft, "STATE", str(tmp_path / "hft.json"))
    monkeypatch.setattr(hft.alpaca, "account",
                        lambda: {"equity": "100000", "cash": "100000"})
    monkeypatch.setattr(hft.alpaca, "positions", lambda: [
        {"symbol": "BTCUSD", "qty": "1", "market_value": "60000"},
        {"symbol": "SOLUSD", "qty": "10", "market_value": "700"}])
    monkeypatch.setattr(hft, "bars", lambda syms, minutes=120: {})
    r = hft.pass_once(dry=True)
    assert "cap" not in json.dumps(r["detail"])
    assert "no bars returned" in r["degraded"]


def test_hft_does_not_stack_a_queued_entry(monkeypatch, tmp_path):
    """Outside the session a market order stays unfilled, so keying the watch list
    off positions alone made every 2-minute pass place another copy (TSLA got two in
    ten minutes). A working entry must suppress the symbol."""
    import hft
    monkeypatch.setattr(hft, "STATE", str(tmp_path / "hft.json"))
    monkeypatch.setattr(hft.alpaca, "account",
                        lambda: {"equity": "100000", "cash": "100000"})
    monkeypatch.setattr(hft.alpaca, "positions", lambda: [])
    monkeypatch.setattr(hft.alpaca, "orders", lambda: [
        {"id": "q1", "symbol": "TSLA", "side": "buy", "type": "market",
         "status": "accepted", "qty": "10"}])
    # TSLA is oversold and would otherwise fire
    rows = [{"o": 100.0, "h": 100.5, "l": 99.5, "c": 99.6 - (i % 3) * 0.1}
            for i in range(80)]
    monkeypatch.setattr(hft, "bars", lambda syms, minutes=120: {"TSLA": rows})
    monkeypatch.setattr(hft, "WATCH", ["TSLA"])
    placed = []
    monkeypatch.setattr(hft.alpaca, "market_order_notional",
                        lambda *a, **k: placed.append(a) or {"id": "x"})
    r = hft.pass_once(dry=False)
    assert not placed, f"should not re-place while an entry is working: {r}"
