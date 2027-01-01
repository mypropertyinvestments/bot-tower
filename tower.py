#!/usr/bin/env python3
"""tower.py — Bot Tower CLI.
  doctor            verify engines + broker connectivity
  list [floor]      list bots (all or one floor)
  run PROFILE.yaml  execute one bot profile now
  cron-gen          emit crontab block from profiles with schedule:
"""
import os, sys, json, glob, yaml, importlib, time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "core"))

from resilience import DEGRADED  # noqa: E402

FLOORS = ["01_desks","02_backtesting","03_risk","04_prediction","05_options",
          "06_technicals","07_stocks","08_crypto","09_forex","10_macro",
          "11_news","12_ainews","13_research"]

def load_profile(path):
    with open(path) as f:
        p = yaml.safe_load(f)
    p["_path"] = path
    return p

def run_profile(p):
    engine = p.get("engine")
    mod = importlib.import_module(engine)
    return mod.run(p)

def cmd_doctor():
    print("== Bot Tower doctor ==")
    ok = True
    for e in FLOORS[:0]: pass
    for name in ["alpaca","marketdata","macro","filings","news","onchain",
                 "backtest","detector","journal","riskgate","desk","predict",
                 "qlib_research"]:
        try:
            m = importlib.import_module(name)
            status = m.check() if hasattr(m, "check") else "ok (no check)"
            bad = any(w in str(status).lower() for w in
                      ("error", "fail", "401", "403", "429", "refused", "timeout", "degraded"))
            if bad:
                ok = False
            print(f"  {name:12} {'❌' if bad else '✅'} {status}")
        except Exception as ex:
            ok = False
            print(f"  {name:12} ❌ {ex}")
    n = len(glob.glob(os.path.join(ROOT,"profiles","*","*.yaml")))
    print(f"  profiles     ✅ {n} bots loaded")
    print("TOWER OK" if ok else "TOWER DEGRADED")

def cmd_list(floor=None):
    pats = [os.path.join(ROOT,"profiles",floor,"*.yaml")] if floor else \
           [os.path.join(ROOT,"profiles",f,"*.yaml") for f in sorted(os.listdir(os.path.join(ROOT,"profiles")))]
    for pat in pats:
        for path in sorted(glob.glob(pat)):
            p = load_profile(path)
            print(f"{p.get('floor','?'):20} {os.path.basename(path)[:-5]:34} "
                  f"[{p.get('mode','research')}] {p.get('engine','?'):10} {p.get('schedule','')}")

def _is_order_action(a):
    """True for any action that can spend money (and so is gated by evidence)."""
    return (a == "manage" or a == "flatten"
            or a.startswith(("buy:", "sell:", "option:")))


def cmd_trade(floors=None, dry=False):
    """One paced pass over every broker bot. Fires are cheap; orders are capped.

    A cron line per bot would put 73 crypto bots on the same */20 tick and race them
    into Alpaca's rate limit, so the scheduler calls this once instead.
    """
    from collections import defaultdict
    import fcntl
    from detector import STATE
    os.makedirs(STATE, exist_ok=True)
    lock_f = open(os.path.join(STATE, ".trade.lock"), "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(json.dumps({"skipped": "another trade pass holds the lock"}))
        return {}
    by_sched = defaultdict(list)
    for path in sorted(glob.glob(os.path.join(ROOT, "profiles", "*", "*.yaml"))):
        p = load_profile(path)
        if p.get("engine") != "alpaca":
            continue
        if floors and p.get("floor") not in floors:
            continue
        # An unproven rule may still observe, but must not place orders. This is the
        # 60-session gate enforced where it actually costs money. Strip EVERY order
        # action, not just manage: `buy:`, `sell:` and `option:*` also spend money,
        # and a held bot carrying one would otherwise trade gated-off.
        if p.get("evidence_gate") == "hold" and not os.environ.get("TOWER_IGNORE_GATE"):
            p = dict(p, actions=[a for a in (p.get("actions") or [])
                                 if not _is_order_action(a)])
            p["gated"] = True
        by_sched[p.get("schedule") or "unscheduled"].append((path, p))
    out = {}
    fired = 0
    for sched, items in sorted(by_sched.items()):
        res = []
        for path, p in items:
            try:
                r = run_profile(p)
            except Exception as ex:
                r = {"error": f"{type(ex).__name__}: {ex}"}
            if isinstance(r, dict):
                for x in (r.get("results") or []):
                    if isinstance(x, dict) and x.get("fired"):
                        fired += 1
            res.append({"bot": p.get("name"), "out": r})
            time.sleep(0.4)          # paced: 73 bots would otherwise burst the API
        out[sched] = res
    # Crypto fills land unprotected (no bracket support) and the CRYPTO floor can
    # open a position after its own exits were sized, so reconcile every pass.
    heal = []
    if not dry:
        try:
            import alpaca
            heal = alpaca.sync_protection()
        except Exception as ex:
            heal = [{"error": f"{type(ex).__name__}: {ex}"}]
    print(json.dumps({"floors": floors, "fired": fired,
                      "schedules": {k: len(v) for k, v in out.items()},
                      "protected": heal,
                      # degraded reads are the bit that silently rots; a pass that
                      # "succeeded" with 40 dropped calls is not a healthy pass
                      "degraded": DEGRADED.take(), "dry": dry}, indent=1))
    return out


def cmd_run(paths):
    if not paths:
        print("usage: tower.py run PROFILE.yaml [MORE.yaml]"); return
    for path in paths:
        try:
            p = load_profile(path)
        except Exception as ex:
            print(json.dumps({"profile": path, "error": f"{type(ex).__name__}: {ex}"}))
            continue
        print(f"▶ running {os.path.basename(path)} ({p.get('engine')})", file=sys.stderr)
        try:
            out = run_profile(p)
        except Exception as ex:
            out = {"profile": os.path.basename(path), "error": f"{type(ex).__name__}: {ex}"}
        print(out if isinstance(out, str) else json.dumps(out, indent=1, default=str)[:2000])

def cmd_cron_gen():
    """One line per schedule group, not one per bot.

    315 individual lines all fire at once; the 73 bots sharing */20 would race into
    the Alpaca rate limit. Grouping means trade() runs them paced, in order.
    """
    from collections import defaultdict
    groups = defaultdict(list)
    for path in sorted(glob.glob(os.path.join(ROOT, "profiles", "*", "*.yaml"))):
        p = load_profile(path)
        sched = p.get("schedule")
        if not sched:
            continue
        groups[sched].append(p)
    lines = ["# bot-tower generated crontab — paste into crontab -e",
             "# trade (paper) runs first so orders are already placed when analysis runs"]
    for sched, bots in sorted(groups.items()):
        floors = sorted({b.get("floor") for b in bots if b.get("floor")})
        broker = [b for b in bots if b.get("engine") == "alpaca"]
        if broker:
            bfloors = sorted({b.get("floor") for b in broker})
            lines.append(f"{sched} cd {ROOT} && /usr/bin/python3 tower.py trade "
                         f"{' '.join(bfloors)} >> logs/trade.log 2>&1")
        rest = [b for b in bots if b.get("engine") != "alpaca"]
        if rest:
            paths = " ".join(os.path.join(ROOT, "profiles", b["floor"], b["name"] + ".yaml")
                             for b in rest)
            lines.append(f"{sched} cd {ROOT} && /usr/bin/python3 tower.py run {paths} "
                         f">> logs/{'-'.join(f.replace('_', '') for f in floors)}.log 2>&1")
    print("\n".join(lines))

PROMOTE_MIN_SESSIONS = 60      # a rule cannot leave research below this sample
PROMOTE_MIN_PF = 1.20          # nor below this profit factor


def cmd_promote(floor=None, apply=False):
    """Audit every rule bot against its own evidence block and hold the ones that
    cannot justify a broker order. The evidence is measured (audit/b60*.json), not
    asserted, which is the whole point: no rule ships on folklore.

    Without --apply this is read-only and reports the fleet's gate state. With
    --apply it rewrites `evidence_gate` and reports any drift from the numbers,
    which is the check that would catch a hand-edit."""
    from collections import defaultdict
    ok, blocked = [], []
    for path in sorted(glob.glob(os.path.join(ROOT, "profiles", "*", "*.yaml"))):
        p = load_profile(path)
        if not p.get("rules"):
            continue
        if floor and p.get("floor") != floor:
            continue
        ev = p.get("evidence") or {}
        s, pf = int(ev.get("sessions") or 0), float(ev.get("pf") or 0)
        why = []
        if s < PROMOTE_MIN_SESSIONS:
            why.append(f"only {s} sessions (< {PROMOTE_MIN_SESSIONS})")
        if pf < PROMOTE_MIN_PF:
            why.append(f"PF {pf:.2f} (< {PROMOTE_MIN_PF})")
        if ev.get("verdict") == "LOSES TO COSTS":
            why.append("verdict LOSES TO COSTS")
        want = "hold" if why else "pass"
        if p.get("evidence_gate") != want:
            why.append(f"gate says {p.get('evidence_gate')} but numbers say {want}")
        (blocked if want == "hold" else ok).append((path, p, ev, why))

    for path, p, ev, why in ok:
        print(f"PASS  {p.get('floor'):16} {p.get('name'):34} {ev.get('rule'):14} "
              f"PF {ev.get('pf'):.2f} {ev.get('sessions')}s {ev.get('window')}")
        if apply:
            q = {k: v for k, v in p.items() if k != "_path"}
            q["evidence_gate"] = "pass"
            q.pop("blocked_by", None)
            with open(path, "w") as f:
                yaml.safe_dump(q, f, sort_keys=False, allow_unicode=True)
            body = open(path).read().replace("mode: research", "mode: paper", 1)
            open(path, "w").write(body)
    for path, p, ev, why in blocked:
        print(f"HOLD  {p.get('floor'):16} {p.get('name'):34} {ev.get('rule') or '-':14} "
              f"PF {float(ev.get('pf') or 0):.2f} — {'; '.join(why)}")
    print(f"\n{len(ok)} pass, {len(blocked)} held" + (" (applied)" if apply else " (dry, use --apply)"))
    return ok, blocked


def main():
    cmd = sys.argv[1] if len(sys.argv)>1 else "doctor"
    if cmd=="doctor": cmd_doctor()
    elif cmd=="list": cmd_list(sys.argv[2] if len(sys.argv)>2 else None)
    elif cmd=="run": cmd_run(sys.argv[2:])
    elif cmd=="cron-gen": cmd_cron_gen()
    elif cmd=="trade": cmd_trade(sys.argv[2:] or None)
    elif cmd=="promote":
        rest = [a for a in sys.argv[2:] if not a.startswith("--")]
        cmd_promote(rest[0] if rest else None, apply="--apply" in sys.argv)
    else: print(__doc__)

if __name__=="__main__":
    try:
        main()
    except BrokenPipeError:      # `tower.py list | head` must not traceback
        try:
            sys.stdout.close()
        except Exception:
            pass
        os._exit(0)
