"""Run both fixed-length discretizations from one physical input."""
import argparse
import copy
import json
from pathlib import Path
import subprocess


def run(solver, dest):
    base = json.loads(Path(__file__).with_name("still_unload.json").read_text())
    for name in ("der", "quadratic"):
        cfg = copy.deepcopy(base)
        if name == "quadratic":
            cfg["model"]["element"] = "quadratic-rod-bilinear"
            for key in ("integrator", "imex_axial_nonlinear_enabled"):
                del cfg["model"][key]
        path = dest / name
        path.mkdir(parents=True, exist_ok=True)
        case = path / "input.json"
        case.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        subprocess.run([str(solver.resolve()), "--case-config", str(case), "--output", str(path)], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("solver", type=Path)
    p.add_argument("destination", type=Path)
    a = p.parse_args()
    run(a.solver, a.destination)
