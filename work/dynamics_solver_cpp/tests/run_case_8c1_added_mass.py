"""Production JSON regression: prescribed reversal with no topology event."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def near(actual, expected, tol):
    if not math.isclose(float(actual), expected, abs_tol=tol, rel_tol=0):
        raise AssertionError(f"{actual} != {expected} (tol {tol})")


def main(exe, case, current_case=None):
    if current_case is None:
        current_case = Path(case).resolve().parents[1] / "f02_uniform_current" / "case.json"
    with tempfile.TemporaryDirectory() as tmp:
        for name, args, tip in [
            ("water", [], (-.001947, -.108226, -.258325)),
            ("structure", ["--ca-n", "0"], (-.007719, -.142269, -.292991)),
            ("half", ["--dt", ".000625"], (-.001935, -.108150, -.258245)),
            ("current", [], (-.00194715, -.108226, -.258315)),
        ]:
            out = Path(tmp) / name
            subprocess.run([exe, "--case-config", current_case if name=="current" else case,
                            *args, "--output", str(out)], check=True)
            with (out/"summary_history.csv").open() as f:
                rows = {float(r["time"]): r for r in csv.DictReader(f)}
            with (out/"nodes_history.csv").open() as f:
                end = {float(r["time"]): r for r in csv.DictReader(f) if int(r["node"]) == 6}
            summary = json.loads((out/"summary.json").read_text())
            near(summary["topology_event_count"], 0, 0)
            near(rows[1.]["payout_speed"], 0, 1e-10)
            for t, z in zip((.1, 1., 2.), tip):
                near(end[t]["z"], z, 5e-5)
                near(rows[t]["payout_deployed_length"], 3.+.05*(t-.5*t*t), 1e-7)
            if name=="current":
                near(end[1.]["x"], 3.01593, 5e-5)
                near(end[2.]["x"], 2.96806, 5e-5)
            water_energy = {"structure": 0, "current": .057699}.get(name, .05476)
            near(summary["consistent_water_kinetic_energy"], water_energy, .0001)
            near(summary["material_momentum_balance_error"], 0, .002)
            near(summary["material_energy_balance_error"], 0, .002)
            for k in ("consistent_water_momentum_x", "consistent_water_momentum_y",
                      "consistent_water_momentum_z", "consistent_water_kinetic_energy"):
                near(rows[2.][k], summary[k], 1e-7)


if __name__ == "__main__":
    main(*sys.argv[1:])
