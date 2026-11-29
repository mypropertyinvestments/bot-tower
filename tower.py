#!/usr/bin/env python3
"""tower.py — Bot Tower CLI.
  doctor            verify engines + broker connectivity
  list [floor]      list bots (all or one floor)
  run PROFILE.yaml  execute one bot profile now
  cron-gen          emit crontab block from profiles with schedule:
"""
import os, sys, json, glob, yaml, importlib

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "core"))

FLOORS = ["01_desks","02_backtesting","03_risk","04_prediction","05_options",
          "06_technicals","07_stocks","08_crypto","09_forex","10_macro",
          "11_news","12_ainews"]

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
                 "backtest","detector","journal","riskgate","desk","predict"]:
        try:
            m = importlib.import_module(name)
            status = m.check() if hasattr(m, "check") else "ok (no check)"
            print(f"  {name:12} ✅ {status}")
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

def cmd_run(paths):
    if not paths:
        print("usage: tower.py run PROFILE.yaml [MORE.yaml]"); return
    for path in paths:
        p = load_profile(path)
        print(f"▶ running {os.path.basename(path)} ({p.get('engine')})")
        out = run_profile(p)
        print(out if isinstance(out,str) else json.dumps(out, indent=1, default=str)[:2000])

def cmd_cron_gen():
    lines = ["# bot-tower generated crontab — paste into crontab -e"]
    for path in sorted(glob.glob(os.path.join(ROOT,"profiles","*","*.yaml"))):
        p = load_profile(path)
        sched = p.get("schedule")
        if not sched: continue
        lines.append(f"{sched} cd {ROOT} && /usr/bin/python3 tower.py run {path} >> logs/{os.path.basename(path)[:-5]}.log 2>&1")
    print("\n".join(lines))

def main():
    cmd = sys.argv[1] if len(sys.argv)>1 else "doctor"
    if cmd=="doctor": cmd_doctor()
    elif cmd=="list": cmd_list(sys.argv[2] if len(sys.argv)>2 else None)
    elif cmd=="run": cmd_run(sys.argv[2:])
    elif cmd=="cron-gen": cmd_cron_gen()
    else: print(__doc__)

if __name__=="__main__":
    main()
