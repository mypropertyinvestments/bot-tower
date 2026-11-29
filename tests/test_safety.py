"""tests/test_safety.py — non-negotiable safety invariants. Run: python3 -m pytest tests/ -q"""
import re, os, sys, glob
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
