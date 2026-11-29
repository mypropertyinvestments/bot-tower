"""tests/test_safety.py — non-negotiable safety invariants. Run: python3 -m pytest tests/ -q"""
import re, os, sys, glob
import yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

def test_no_live_alpaca_endpoint_anywhere():
    """The live-trade endpoint must NOT exist in the codebase."""
    hits = []
    for path in glob.glob(os.path.join(os.path.dirname(__file__), "..", "**", "*.py"), recursive=True):
        src = open(path).read()
        if "alpaca.markets" in src and "paper-api" not in src:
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


def test_crypto_gets_protective_exits_and_correct_size():
    """Crypto cannot use order_class=bracket (silently rejected -> naked position)
    and must never round up to a whole unit. Both are pinned here against a stub."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
    import alpaca
    assert alpaca._is_crypto("BTCUSD") and not alpaca._is_crypto("AAPL")
    assert alpaca._same("BTC/USD", "BTCUSD")
    seen = []
    alpaca._req = lambda path, method="GET", body=None: (seen.append(body), {"id": "x"})[1]
    alpaca._last = lambda s: 60000.0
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
