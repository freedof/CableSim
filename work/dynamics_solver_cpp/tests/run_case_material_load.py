"""Check distributed-load references through the public JSON and diagnostics."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def check(exe, folder):
    def run(name, reference=None, moving=True, start=0.05, failure=None):
        load = {"s0": start, "s1": 0.25, "force_per_length": [0, 0, 2]}
        if reference is not None:
            load["reference"] = reference
        cfg = {
            "geometry": {"line_length": 2, "ds": 0.5, "initial": {"kind": "horizontal-x"}},
            "time": {"dt": 0.0025, "t_end": 5 if moving else 0.1},
            "model": {"element": "der-axial", "integrator": "imex-axial"},
            "line": {"EA": 1000, "EI": 0, "mass_per_length": 1, "wet_weight_per_length": 0,
                     "Cd_n": 0, "Cd_t": 0},
            "loads": {"distributed_forces": [load]},
            "output": {"directory": str(folder/name), "history_interval": 10},
        }
        if moving:
            cfg["topology"] = {"kind": "payout-retrieval", "payout_retrieval": {
                "speed": 0.2, "initial_first_edge_length": 0.30, "min_first_edge_length": 0.10,
                "material_transport_enabled": True, "bidirectional_transport_enabled": True,
                "speed_time_function": {"kind": "piecewise-linear", "points": [[0,-1],[2,-1],[3,1],[5,1]]}}}
        path = folder/(name+".json")
        path.write_text(json.dumps(cfg), encoding="utf-8")
        result = subprocess.run([exe, "--case-config", str(path)], capture_output=True, text=True)
        if failure:
            assert result.returncode and failure in result.stderr, result.stderr
            return
        assert result.returncode == 0, result.stderr
        output = folder/name
        exported = json.loads((output/"case.json").read_bytes())["distributed_forces"][0]
        assert exported.get("reference", "fairlead") == (reference or "fairlead")
        return output

    old = run("omitted")
    explicit = run("fairlead", "fairlead")
    material = run("material", "material")
    fixed = run("fixed", moving=False)
    fixed_material = run("fixed_material", "material", moving=False)
    for name in ("nodes_history.csv", "edges_history.csv", "summary_history.csv"):
        assert (old/name).read_bytes() == (explicit/name).read_bytes()
        assert (fixed/name).read_bytes() == (fixed_material/name).read_bytes()

    with (material/"summary_history.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        t = float(row["time"])
        # Analytic reeled-in length: constant retrieval, ramp reversal, constant payout.
        travel = .2*t if t<=2 else .4+.2*(t-2)-.2*(t-2)**2 if t<=3 else .4-.2*(t-3)
        expected = 2*max(0, .25-max(.05, travel))
        assert math.isclose(float(row["external_distributed_force_total_z"]), expected, abs_tol=3e-5), row
    summary = json.loads((material/"summary.json").read_bytes())
    assert summary["completed"] and summary["payout_node_release_count"] and summary["payout_node_retrieval_count"]
    assert abs(float(rows[-1]["time"])-5) < 1e-8
    with (old/"summary_history.csv").open(newline="") as stream:
        assert all(abs(float(r["external_distributed_force_total_z"])-.4)<1e-9 for r in csv.DictReader(stream))
    onboard = run("initially_partial", "material", start=-.10)
    with (onboard/"summary_history.csv").open(newline="") as stream:
        assert abs(float(next(csv.DictReader(stream))["external_distributed_force_total_z"])-.5)<1e-9
    run("typo", "materail", failure="reference must be fairlead or material")
    run("invalid_fairlead", start=-.10, failure="must be non-negative")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(sys.argv[1], Path(tmp))
