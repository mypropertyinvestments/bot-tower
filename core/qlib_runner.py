#!/usr/bin/env python3
"""qlib_runner.py — runs INSIDE the qlib venv (not the tower python).

Usage: qlib_runner.py WORKFLOW_YAML
Executes the workflow through qlib's own `qrun` pipeline (qlib.cli.run), which
handles SignalRecord/PortAnaRecord correctly for this qlib version, then prints
ONE JSON object with the latest run's metrics. Progress goes to stderr only.
"""
import sys, json, os

def main():
    if len(sys.argv) != 2:
        print(json.dumps({"ok": False, "error": "usage: qlib_runner.py WORKFLOW_YAML"}))
        return 1
    workflow_path = sys.argv[1]
    mlf = os.path.expanduser("~/.qlib/mlruns")
    os.makedirs(mlf, exist_ok=True)
    os.environ.setdefault("MLFLOW_TRACKING_URI", "file://" + mlf)
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")   # new mlflow refuses filestore by default
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    os.environ.setdefault("MLFLOW_ENABLE_SYSTEM_METRICS_LOGGING", "0")

    # qlib's CLI entry is qlib.cli.run.workflow(path, experiment_name, uri_folder);
    # it writes the mlflow store under <cwd>/<uri_folder>, so anchor cwd at ~/.qlib.
    from qlib.cli.run import workflow as qrun
    exp_name = os.environ.get("TOWER_QLIB_EXP", "tower_qlib_research")
    os.chdir(os.path.expanduser("~/.qlib"))
    qrun(workflow_path, exp_name, "mlruns")

    # metrics land in the mlflow filestore; read the newest run back
    import mlflow
    from mlflow.tracking import MlflowClient
    client = MlflowClient(tracking_uri="file://" + mlf)
    exp = client.get_experiment_by_name(exp_name)
    if exp is None:
        print(json.dumps({"ok": False, "error": "no mlflow experiment after qrun"}))
        return 1
    runs = client.search_runs([exp.experiment_id], order_by=["attributes.start_time DESC"],
                              max_results=1)
    if not runs:
        print(json.dumps({"ok": False, "error": "no mlflow runs after qrun"}))
        return 1
    r = runs[0]
    metrics = {k: v for k, v in r.data.metrics.items() if isinstance(v, (int, float))}
    print(json.dumps({"ok": True, "metrics": metrics, "run_id": r.info.run_id}))
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # fail-closed: always JSON out
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))
        sys.exit(1)
