#!/usr/bin/env python3
"""run_audit.py — execute EVERY bot profile and every engine, record hard results.

Levels tested:
  L0 schema     — every YAML parses + required fields + engine exists
  L1 engine     — each of the 12 engines' check() 
  L2 profile    — run every bot live (timeout, isolated state/journal dirs)
  L3 safety     — the safety invariant suite
  L4 CLI        — doctor / list / run / cron-gen contract

Output: audit/results.json + audit/REPORT.md
"""
import os, sys, json, glob, time, yaml, importlib, traceback, subprocess
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))

AUDIT = os.path.join(ROOT, "audit")
STATE = os.path.join(AUDIT, "sandbox_state")
JOURNAL = os.path.join(AUDIT, "sandbox_journal")
os.makedirs(STATE, exist_ok=True)
os.makedirs(JOURNAL, exist_ok=True)
os.environ["TOWER_STATE"] = STATE
os.environ["TOWER_JOURNAL"] = JOURNAL

TIMEOUT = int(os.environ.get("AUDIT_TIMEOUT", "45"))
WORKERS = int(os.environ.get("AUDIT_WORKERS", "8"))

REQUIRED = ["name", "title", "floor", "engine", "mode", "source"]
ENGINES = ["alpaca","marketdata","macro","filings","news","onchain","backtest",
           "detector","journal","riskgate","desk","predict"]
MODES = {"research", "paper", "you-approve"}


def l0_schema():
    """Validate every profile file. Returns list of per-file verdicts."""
    out = []
    for path in sorted(glob.glob(os.path.join(ROOT, "profiles", "*", "*.yaml"))):
        rel = os.path.relpath(path, ROOT)
        try:
            p = yaml.safe_load(open(path)) or {}
            probs = [f"missing:{k}" for k in REQUIRED if not p.get(k)]
            if p.get("engine") not in ENGINES:
                probs.append(f"bad-engine:{p.get('engine')}")
            if p.get("mode") not in MODES:
                probs.append(f"bad-mode:{p.get('mode')}")
            if not isinstance(p.get("source"), dict):
                probs.append("source-not-dict")
            if not p.get("origin", {}).get("grok_bot"):
                probs.append("no-origin-link")
            out.append({"file": rel, "ok": not probs, "problems": probs})
        except Exception as ex:
            out.append({"file": rel, "ok": False, "problems": [f"parse:{ex}"]})
    return out


def l1_engines():
    out = []
    for name in ENGINES:
        try:
            m = importlib.import_module(name)
            status = m.check() if hasattr(m, "check") else "no check()"
            bad = str(status).startswith("❌") or "fail" in str(status).lower()
            out.append({"engine": name, "ok": not bad, "status": str(status)[:160]})
        except Exception as ex:
            out.append({"engine": name, "ok": False, "status": f"{type(ex).__name__}: {ex}"})
    return out


def _run_one(path):
    """Run one profile in-process with its own thread; capture exception."""
    rel = os.path.relpath(path, ROOT)
    t0 = time.time()
    try:
        p = yaml.safe_load(open(path)) or {}
        p["_path"] = path
        mod = importlib.import_module(p["engine"])
        res = mod.run(p)
        dt = round(time.time() - t0, 2)
        text = res if isinstance(res, str) else json.dumps(res, default=str)
        empty = not str(text).strip()
        return {"file": rel, "engine": p.get("engine"), "floor": p.get("floor"),
                "mode": p.get("mode"), "ok": not empty, "secs": dt,
                "status": "EMPTY-OUTPUT" if empty else "ok",
                "out": str(text)[:400]}
    except Exception as ex:
        return {"file": rel, "ok": False, "secs": round(time.time() - t0, 2),
                "status": f"{type(ex).__name__}: {str(ex)[:180]}",
                "tb": traceback.format_exc()[-700:]}


def l2_run_all():
    files = sorted(glob.glob(os.path.join(ROOT, "profiles", "*", "*.yaml")))
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        return list(ex.map(_run_one, files))


def l3_safety():
    sys.path.insert(0, ROOT)
    from tests import test_safety as T
    out = []
    for fn in ["test_no_live_alpaca_endpoint_anywhere", "test_alpaca_engine_has_paper_only",
               "test_research_mode_blocks_orders", "test_trades_on_its_own_maps_to_you_approve",
               "test_riskgate_vetoes_leverage", "test_detector_fire_once_state"]:
        try:
            getattr(T, fn)()
            out.append({"check": fn, "ok": True})
        except Exception as ex:
            out.append({"check": fn, "ok": False, "err": f"{type(ex).__name__}: {ex}"})
    return out


def l4_cli():
    out = []
    for args in (["doctor"], ["list", "10_macro"], ["cron-gen"]):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tower.py")] + args,
                           capture_output=True, text=True, timeout=180)
        out.append({"cmd": " ".join(args), "ok": r.returncode == 0,
                    "code": r.returncode, "head": (r.stdout or r.stderr)[:300]})
    # run command on one profile
    one = sorted(glob.glob(os.path.join(ROOT, "profiles", "10_macro", "*.yaml")))[0]
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tower.py"), "run", one],
                       capture_output=True, text=True, timeout=180)
    out.append({"cmd": "run <profile>", "ok": r.returncode == 0, "code": r.returncode,
                "head": (r.stdout or r.stderr)[:300]})
    return out


def main():
    print("L0 schema…"); l0 = l0_schema()
    print("L1 engines…"); l1 = l1_engines()
    print(f"L2 running {len(glob.glob(os.path.join(ROOT,'profiles','*','*.yaml')))} profiles "
          f"({WORKERS} workers)…"); l2 = l2_run_all()
    print("L3 safety…"); l3 = l3_safety()
    print("L4 CLI…"); l4 = l4_cli()

    res = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "L0_schema": l0, "L1_engines": l1, "L2_profiles": l2, "L3_safety": l3, "L4_cli": l4}

    def tally(rows, key="ok"):
        return {"total": len(rows), "pass": sum(1 for r in rows if r.get(key)),
                "fail": sum(1 for r in rows if not r.get(key))}
    res["summary"] = {k: tally(v) for k, v in
                      [("L0_schema", l0), ("L1_engines", l1), ("L2_profiles", l2),
                       ("L3_safety", l3), ("L4_cli", l4)]}
    res["verdict"] = "PASS" if all(v["fail"] == 0 for v in res["summary"].values()) else "FAIL"

    json.dump(res, open(os.path.join(AUDIT, "results.json"), "w"), indent=1)

    # failure clusters
    clusters = {}
    for r in l2:
        if not r.get("ok"):
            clusters.setdefault(r.get("status", "?")[:70], []).append(r["file"])
    res["failure_clusters"] = {k: {"count": len(v), "sample": v[:4]} for k, v in
                               sorted(clusters.items(), key=lambda x: -len(x[1]))}
    json.dump(res, open(os.path.join(AUDIT, "results.json"), "w"), indent=1)

    print(json.dumps(res["summary"], indent=1))
    print("VERDICT:", res["verdict"])
    return res


if __name__ == "__main__":
    main()
