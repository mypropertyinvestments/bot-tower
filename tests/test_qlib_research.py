"""Safety tests for the qlib_research research-only engine."""
import os, sys, importlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))


def test_qlib_engine_has_no_order_path():
    src = open(os.path.join(ROOT, "core", "qlib_research.py")).read()
    for token in ("market_order_notional", "order_class", "cancel_order",
                  "place_order", "import alpaca"):
        assert token not in src, f"order-path token leaked into qlib engine: {token}"


def test_qlib_runner_has_no_order_path():
    src = open(os.path.join(ROOT, "core", "qlib_runner.py")).read()
    for token in ("market_order", "alpaca", "buy", "sell"):
        assert token not in src, f"order-path token leaked into qlib runner: {token}"


def test_qlib_profiles_are_research_mode():
    import glob
    paths = glob.glob(os.path.join(ROOT, "profiles", "13_research", "*.yaml"))
    assert paths, "no qlib research profiles found"
    import yaml
    for path in paths:
        with open(path) as f:
            p = yaml.safe_load(f)
        assert p.get("mode") == "research", f"{path} is not research mode"
        assert p.get("engine") == "qlib_research"


def test_qlib_research_profiles_absent_from_trade_floors():
    # 13_research must never appear as a broker floor
    import glob, yaml
    for path in glob.glob(os.path.join(ROOT, "profiles", "13_research", "*.yaml")):
        with open(path) as f:
            p = yaml.safe_load(f)
        assert "actions" not in p, "research profiles must not carry order actions"
        assert "risk" not in p, "research profiles must not carry a risk block"
