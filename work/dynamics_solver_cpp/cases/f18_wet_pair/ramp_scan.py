"""Run the three-point wet rod cycle with matched travel and variable speed ramps."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

from three import config


RAMPS = (0.25, 0.5, 1., 2.)
MESHES = (0.5, 0.25, 0.125)
TRAVEL = 1.35
STARTS = (1., 50.)


def case(ramp, ds=0.5, divisor=1):
    c = config()
    c["geometry"]["ds"] = ds
    c["time"]["dt"] /= divisor
    c["time"]["max_steps"] *= divisor
    for load in c["loads"]["nodal_forces"]:
        load["node"] = round(c["geometry"]["line_length"]/ds)
    winch = c["topology"]["payout_retrieval"]
    winch.update(initial_first_edge_length=ds, min_first_edge_length=ds/2)
    # Two equal linear ramps contribute the area of one full-speed ramp.
    full = TRAVEL / winch["speed"]
    points = [[0, 0]]
    for start, sign in zip(STARTS, (1, -1)):
        points.extend([[start, 0], [start+ramp, sign], [start+full, sign], [start+full+ramp, 0]])
    points.append([c["time"]["t_end"], 0])
    winch["speed_time_function"]["points"] = points
    return c


def folder(root, ramp):
    return root / f"ramp_{round(1000*ramp)}ms"


def run(root, exe, ramp, ds, divisor):
    out = folder(root, ramp)
    out.mkdir(parents=True, exist_ok=True)
    inp = out / "input.json"
    inp.write_text(json.dumps(case(ramp, ds, divisor), indent=2), encoding="utf-8")
    print(f"Running {out}", flush=True)
    subprocess.run([str(exe.resolve()), str(inp), str(out), "--three-joint-ramp"], check=True)
    print(f"Finished {out}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--ds", type=float, choices=MESHES, default=.5)
    parser.add_argument("--divisor", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--ramps", type=float, choices=RAMPS, nargs="+", default=RAMPS)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    with ThreadPoolExecutor(args.jobs) as pool:
        tasks = [pool.submit(run, args.root, args.exe, r, args.ds, args.divisor)
                 for r in dict.fromkeys(args.ramps)]
        for task in tasks:
            task.result()
