"""Dynamic equal-tension split with a loaded tip and a retained inlet corner."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def near(x, y, tol):
    if not math.isclose(float(x), float(y), abs_tol=tol, rel_tol=0):
        raise AssertionError(f"{x} != {y} (tol {tol})")


def direction(p, q):
    return [float(q[k])-float(p[k]) for k in ("x", "y", "z")]


def angle(a, b):
    return math.degrees(math.acos(max(-1., min(1., sum(x*y for x, y in zip(a, b)) /
                                                (math.hypot(*a)*math.hypot(*b))))))


def main(exe, case):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        subprocess.run([exe, "--case-config", case, "--output", tmp], check=True)
        summary = json.loads((out / "summary.json").read_text())
        assert summary["release_split_result"] == "equal-tension"
        near(summary["topology_event_count"], 1, 0)
        near(summary["topology_event_time"], 1, 1e-10)
        near(summary["payout_deployed_length"], 1.255, 1e-7)
        for part in ("parent", "near", "far"):
            near(summary[f"release_{part}_tension"], 1.93021, 1e-4)
        for key in ("material_mass", "material_momentum", "material_kinetic_energy",
                    "water_momentum", "water_kinetic_energy"):
            near(summary[f"topology_event_{key}_jump"], 0, 1e-12)
        with (out / "nodes_history.csv").open() as f:
            nodes = sorted((r for r in csv.DictReader(f) if float(r["time"]) == 1.),
                           key=lambda r: int(r["node"]))
        a, q, b, c = nodes
        near(angle(direction(a, q), direction(q, b)), 0, .001)
        near(angle(direction(a, b), direction(b, c)), 8.173, .01)
        old = json.loads(Path(case).read_text())
        del old["topology"]["payout_retrieval"]["water_bent_release_enabled"]
        for name in ("omitted", "explicit_false"):
            if name == "explicit_false":
                old["topology"]["payout_retrieval"]["water_bent_release_enabled"] = False
            path = out / (name + ".json")
            path.write_text(json.dumps(old))
            variant = out / name
            subprocess.run([exe, "--case-config", str(path), "--output", str(variant)], check=True)
            assert json.loads((variant / "case.json").read_text())["water_bent_release_enabled"]
            for file in ("summary_history.csv", "nodes_history.csv", "edges_history.csv"):
                assert (variant / file).read_bytes() == (out / file).read_bytes(), (name, file)


if __name__ == "__main__":
    main(*sys.argv[1:])
