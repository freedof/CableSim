"""One dynamic release through the JSON interface; frozen transverse tests live in C++."""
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


def main(exe, case):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        subprocess.run([exe, "--case-config", case, "--output", tmp], check=True)
        if json.loads((out / "case.json").read_text())["water_collinear_events_enabled"] is not True:
            raise AssertionError("missing explicit event opt-in")
        summary = json.loads((out / "summary.json").read_text())
        near(summary["topology_event_count"], 1, 0)
        near(summary["topology_event_time"], 1, 1e-10)
        near(summary["payout_deployed_length"], 1.255, 1e-7)
        with (out / "summary_history.csv").open() as f:
            event = next(r for r in csv.DictReader(f) if int(r["topology_event_count"]) == 1)
        near(event["time"], 1, 1e-10)
        near(event["payout_deployed_length"], 1.25, 1e-8)
        near(event["payout_node_release_count"], 1, 0)
        for key in ("material_mass", "material_momentum", "material_kinetic_energy",
                    "water_momentum", "water_kinetic_energy"):
            for record in (event, summary):
                near(record[f"topology_event_{key}_jump"], 0, 1e-12)
        near(summary["topology_event_kinetic_energy_before"], .00526285, 1e-7)
        near(summary["consistent_water_kinetic_energy"], .00266685, 1e-7)


if __name__ == "__main__":
    main(*sys.argv[1:])
