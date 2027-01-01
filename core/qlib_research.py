"""qlib_research.py — Microsoft Qlib research engine (MIT, github.com/microsoft/qlib).

RESEARCH-ONLY by construction: produces ML-model evidence (IC, ICIR, annualised
return) that the promotion gate can weigh. There is no order code in this file
and none may be added — the fleet's money path stays in core/alpaca.py.

The qlib stack lives in its own venv (~/.venvs/qlib) so the tower's stdlib-only
engines are never polluted. This module shells out to that venv's python and
parses a single JSON line off stdout. Data: qlib US daily (Yahoo-sourced),
~2000-01 to 2020-11 as shipped by `scripts/get_data.py --region us`.
"""
import os, json, subprocess, tempfile

QLIB_PY = os.environ.get("TOWER_QLIB_PY", os.path.expanduser("~/.venvs/qlib/bin/python"))
QLIB_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qlib_runner.py")
QLIB_DATA = os.environ.get("TOWER_QLIB_DATA", os.path.expanduser("~/.qlib/qlib_data/us_data"))

# US workflow modelled on qlib's own LightGBM/Alpha158 benchmark, re-dated to the
# shipped dataset range. Train/valid/test split: 2004-2016 / 2017-2018 / 2019-2020-10.
US_WORKFLOW = """
qlib_init:
    provider_uri: "{data}"
    region: us
market: &market all
benchmark: &benchmark SPY
data_handler_config: &data_handler_config
    start_time: 2004-01-01
    end_time: 2020-10-30
    fit_start_time: 2004-01-01
    fit_end_time: 2016-12-31
    instruments: *market
port_analysis_config: &port_analysis_config
    strategy:
        class: TopkDropoutStrategy
        module_path: qlib.contrib.strategy
        kwargs:
            signal: <PRED>
            topk: {topk}
            n_drop: {n_drop}
    backtest:
        start_time: 2019-01-01
        end_time: 2020-10-30
        account: 100000
        benchmark: *benchmark
        exchange_kwargs:
            deal_price: close
            open_cost: 0.0005
            close_cost: 0.0015
            min_cost: 5
task:
    model:
        class: LGBModel
        module_path: qlib.contrib.model.gbdt
        kwargs:
            loss: mse
            colsample_bytree: 0.8879
            learning_rate: 0.0421
            subsample: 0.8789
            lambda_l1: 205.6999
            lambda_l2: 580.9768
            max_depth: 8
            num_leaves: 210
            num_threads: 8
    dataset:
        class: DatasetH
        module_path: qlib.data.dataset
        kwargs:
            handler:
                class: Alpha158
                module_path: qlib.contrib.data.handler
                kwargs: *data_handler_config
            segments:
                train: [2004-01-01, 2016-12-31]
                valid: [2017-01-01, 2018-12-31]
                test: [2019-01-01, 2020-10-30]
    record:
        - class: SignalRecord
          module_path: qlib.workflow.record_temp
        - class: PortAnaRecord
          module_path: qlib.workflow.record_temp
          kwargs:
            config: *port_analysis_config
exp:
    name: tower_qlib_research
"""


def check():
    """doctor hook: venv python, qlib import, runner script, dataset present."""
    if not os.path.exists(QLIB_PY):
        return f"error: qlib venv python missing at {QLIB_PY}"
    if not os.path.exists(QLIB_RUNNER):
        return f"error: runner missing at {QLIB_RUNNER}"
    if not os.path.isdir(QLIB_DATA):
        return f"error: dataset missing at {QLIB_DATA} (run scripts/get_data.py qlib_data --region us)"
    try:
        r = subprocess.run([QLIB_PY, "-c", "import qlib;print(qlib.__version__)"],
                           capture_output=True, text=True, timeout=60)
        ver = r.stdout.strip()
        if r.returncode != 0:
            return f"error: qlib import failed: {r.stderr.strip()[:200]}"
        return f"ok qlib {ver} on {os.path.basename(QLIB_DATA)}"
    except subprocess.TimeoutExpired:
        return "error: qlib import timed out"


def run(p):
    """Execute one qlib research profile. Profile fields:
    source:
      topk: 30 (default)
      n_drop: 3 (default)
    Returns metrics dict or {"error": ...}. Never places orders."""
    try:
        src = (p or {}).get("source") or {}
        topk = int(src.get("topk", 30))
        n_drop = int(src.get("n_drop", 3))
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(US_WORKFLOW.format(data=QLIB_DATA, topk=topk, n_drop=n_drop))
            wf_path = f.name
        env = dict(os.environ)
        env["TOWER_QLIB_DATA"] = QLIB_DATA
        env.setdefault("TOWER_QLIB_REGION", "us")
        r = subprocess.run([QLIB_PY, QLIB_RUNNER, wf_path],
                           capture_output=True, text=True, timeout=5400, env=env)
        os.unlink(wf_path)
        # stdout must be JSON lines only; anything else is a defect
        out = [ln for ln in r.stdout.strip().splitlines() if ln.startswith("{")]
        if not out:
            return {"error": f"qlib_runner produced no JSON (rc={r.returncode})",
                    "stderr_tail": r.stderr.strip()[-400:]}
        res = json.loads(out[-1])
        if not res.get("ok"):
            return {"error": res.get("error", "unknown qlib failure")}
        m = res.get("metrics", {})
        g = lambda k: m.get(f"1day.excess_return_with_cost.{k}")
        return {
            "engine": "qlib_research",
            "model": "LightGBM/Alpha158",
            "market": "us/all",
            "topk": topk, "n_drop": n_drop,
            "valid_l2": m.get("l2.valid"),
            "train_l2": m.get("l2.train"),
            "annualized_excess_return": g("annualized_return"),
            "information_ratio": g("information_ratio"),
            "max_drawdown": g("max_drawdown"),
            "annualized_excess_return_no_cost": m.get(
                "1day.excess_return_without_cost.annualized_return"),
            "note": "research-only evidence for the promotion gate; no orders produced",
        }
    except subprocess.TimeoutExpired:
        return {"error": "qlib run exceeded 90 min timeout"}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
