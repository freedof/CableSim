"""Check CLI failure propagation and consistency of the last accepted output."""

import argparse
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "dynamics_solver_report"))
from render_report import make_checks, make_history, read_csv, read_json


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def near(a, b, tolerance=1e-6):
    a, b = float(a), float(b)
    assert math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tolerance, (a, b)


def run(exe, folder, args, expected_success):
    common = ["--output", str(folder), "--element-model", "der-axial", "--integrator", "imex-axial",
              "--imex-axial-nonlinear", "--line-length", "3", "--ds", ".5", "--mass-per-length", ".5",
              "--wet-weight", "1", "--ea", "10000", "--damping", "0", "--cd-n", "0", "--cd-t", "0",
              "--current-x", "0", "--history-interval", "100"]
    result = subprocess.run([str(exe), *common, *args], capture_output=True, text=True, timeout=60)
    assert (result.returncode == 0) == expected_success, (result.returncode, result.stdout, result.stderr)
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["completed"] == expected_success
    assert summary["run_status"] == ("completed" if expected_success else "failed")
    if not expected_success:
        assert summary["run_message"] and summary["run_message"] in result.stderr
    checks = make_checks(read_json(folder / "case.json"), summary, read_csv(folder / "line.csv"),
                         read_csv(folder / "edges.csv"), make_history(folder))
    assert next(item["passed"] for item in checks if item["name"] == "run completion") == expected_success
    history = rows(folder / "summary_history.csv")
    near(history[-1]["time"], summary["final_time"])
    assert int(history[-1]["step"]) == summary["step_count"]
    edges = rows(folder / "edges.csv")
    edge_history = [r for r in rows(folder / "edges_history.csv") if int(r["step"]) == summary["step_count"]]
    assert len(edges) == len(edge_history)
    for edge, saved in zip(edges, edge_history):
        for key in ("length", "rest_length", "strain", "tension"):
            near(edge[key], saved[key])
    return summary


def check_numerics(exe, folder):
    case = dict(model=dict(element="der-axial", integrator="imex-axial", compression="tension-only"),
                geometry=dict(line_length=10, ds=1, initial=dict(kind="vertical-down")),
                line=dict(EA=18064157758.14131, EI=0, mass_per_length=.6204645490839843,
                          wet_weight_per_length=5.297019738263666, diameter=.01, damping_per_length=.1,
                          Cd_n=1.2, Cd_t=.05, added_mass_enabled=False),
                environment=dict(water=dict(rho=1025, current=dict(kind="still", velocity=[0,0,0]))),
                boundary=dict(kind="prescribed-motion", tow_point=dict(position=[0,0,0],
                              motion=dict(kind="sinusoidal", amplitude=[4,0,0], frequency_hz=.1))),
                time=dict(dt=.1, t_end=12, max_steps=100), output=dict(history_interval=100))
    input_file = folder / "input.json"
    input_file.write_text(json.dumps(case), encoding="utf8")
    for name, extra in [("short", []), ("unstable", ["--max-steps", "120"])]:
        out = folder / name
        result = subprocess.run([str(exe), "--case-config", str(input_file), "--output", str(out), *extra],
                                capture_output=True, text=True, timeout=30)
        assert result.returncode != 0, result.stdout
        summary = json.loads((out / "summary.json").read_bytes())
        assert not summary["completed"] and summary["run_status"] == "failed"
        msg = summary["run_message"]
        assert msg in result.stderr
        if not extra:
            assert "max_steps=100" in msg and "at least 120" in msg and summary["step_count"] == 0, msg
        else:
            assert "non-finite" in msg and "field=" in msg and ("node=" in msg or "edge=" in msg), msg
            assert 0 < summary["step_count"] < 100
            assert "step="+str(summary["step_count"]+1)+" " in msg
            assert "time_s=" in msg
        hist = rows(out / "summary_history.csv")
        assert len(hist) == (2 if extra else 1)
        assert int(hist[-1]["step"]) == summary["step_count"]
        near(hist[-1]["time"], summary["final_time"])
        near(hist[-1]["fairlead_tension"], summary["fairlead_tension"])
        for file in [*out.glob("*.csv"), *out.glob("*.json")]:
            data = file.read_text(encoding="utf8").lower()
            assert "nan" not in data and "inf" not in data, file
    assert json.loads(input_file.read_bytes()) == case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="solver_failure_") as temp:
        folder = Path(temp)
        ok = run(args.exe, folder / "reuse", ["--dt", ".01", "--t-end", ".1"], True)
        near(ok["final_time"], .1)
        # Reusing an output folder must replace a previous successful summary.
        failed = run(args.exe, folder / "reuse", ["--dt", "1", "--t-end", "10"], False)
        assert "did not converge" in failed["run_message"]
        budget = run(args.exe, folder / "budget", ["--dt", ".01", "--t-end", ".1", "--max-steps", "2"], False)
        assert "max_steps" in budget["run_message"] and budget["step_count"] == 0
        exact = run(args.exe, folder / "rounding", ["--dt", ".01", "--t-end", ".07", "--max-steps", "7"], True)
        assert exact["step_count"] == 7
        check_numerics(args.exe, folder)
        payout = run(args.exe, folder / "payout", ["--payout-material-transport", "--payout-speed", ".05",
                     "--payout-initial-first-edge-length", ".25", "--payout-min-first-edge-length", ".25",
                     "--dt", ".2", "--t-end", "2"], False)
        assert 0 < payout["final_time"] < 2 and payout["step_count"] > 0
        history = rows(folder / "payout" / "summary_history.csv")
        near(history[-1]["payout_deployed_length"], payout["payout_deployed_length"])
        near(payout["payout_deployed_length"], 2.75 + .05 * payout["final_time"])
        overlap = run(args.exe, folder / "overlap", ["--payout-material-transport", "--payout-speed", "1",
                      "--payout-initial-first-edge-length", ".25", "--payout-min-first-edge-length", ".25",
                      "--wet-weight", "0", "--dt", ".0025", "--t-end", "2", "--history-interval", "1"], True)
        assert overlap["payout_node_release_count"] == 4
        events = {}
        for row in rows(folder / "overlap" / "summary_history.csv"):
            count = int(row["payout_node_release_count"])
            if count and count not in events:
                events[count] = float(row["topology_event_time"])
                near(row["payout_first_edge_rest_length"], .25, 1e-10)
        assert len(events) == 4
        for count, time in events.items():
            near(time, count * .5, 1e-10)
        zero_ea = run(args.exe, folder / "zero_ea", ["--payout-material-transport", "--payout-speed", "1",
                       "--payout-initial-first-edge-length", ".25", "--payout-min-first-edge-length", ".25",
                       "--wet-weight", "0", "--ea", "0", "--dt", "1", "--t-end", "2"], True)
        assert zero_ea["payout_node_release_count"] == 4
        near(zero_ea["payout_deployed_length"], 4.75)
        # Auto step budget must include event alignment even when wave CFL is absent.
        assert zero_ea["step_count"] >= 4
    print("run_case_failure_checks_ok")


if __name__ == "__main__":
    main()
