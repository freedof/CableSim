"""Check the actual run_case JSON entry point against the independent 8A-3 audit."""
import argparse
import csv
import filecmp
import json
import math
from pathlib import Path
import subprocess
import tempfile


# Each row: parent, near, far, insertion shift (m), maximum near tension in 100 ms, peak delay (ms).
REFERENCE = {
    "load-balanced": [
        (1.332113929, 1.544471069, 1.225935358, 5.30892852e-6, 1.573516598, 62.490562),
        (2.525519021, 2.744712166, 2.415922448, 5.47982863e-6, 2.774478978, 95.282639),
        (3.364586267, 3.586031012, 3.253863894, 5.53611864e-6, 3.597232504, 99.923027)],
    "equal-tension": [
        (1.332113929, 1.332113929, 1.332113929, 0, 1.636048372, 4.021670),
        (2.525519021, 2.525519021, 2.525519021, 0, 2.839068461, 4.021670),
        (3.364586267, 3.364586267, 3.364586267, 0, 3.681132851, 4.021670)]}


def near(value, expected, tol):
    if not math.isclose(float(value), expected, rel_tol=0, abs_tol=tol):
        raise ValueError(f"got {value}, expected {expected} +/- {tol}")


def check(out, policy):
    final = json.loads((out / "summary.json").read_text())
    if not final["completed"] or final["topology_event_count"] != 3:
        raise ValueError("did not complete three releases")
    near(final["final_time"], 32, 1e-9)
    if json.loads((out / "case.json").read_text())["release_split_policy"] != policy:
        raise ValueError("wrong resolved policy")
    with (out / "summary_history.csv").open() as f:
        events = [r for r in csv.DictReader(f) if r["time"] == r["topology_event_time"]]
    with (out / "edges_history.csv").open() as f:
        history = [(float(r["time"]), float(r["tension"])) for r in csv.DictReader(f) if r["edge"] == "0"]
    if len(events) != 3:
        raise ValueError("missing release snapshots")
    for i, (event, ref) in enumerate(zip(events, REFERENCE[policy])):
        t = float(event["time"])
        near(t, 11 + 10*i, 1e-8)
        if event["release_split_result"] != policy:
            raise ValueError(f"unexpected result: {event['release_split_result']}")
        for key, value in zip(("parent", "near", "far"), ref[:3]):
            near(event[f"release_{key}_tension"], value, 1e-7)
        near(event["release_split_shift"], ref[3], 1e-11)
        window = [(tt, T) for tt, T in history if t <= tt <= t+.1]
        if len(window) != 324:
            raise ValueError("incomplete release window")
        peak_t, peak = max(window, key=lambda item: item[1])
        near(peak, ref[4], 1e-7)
        near(1000*(peak_t-t), ref[5], 1e-4)
        print(f"{policy}, {t:.0f} s: children {ref[1]:.6f}/{ref[2]:.6f} N, peak {peak:.6f} N")


def run(exe, example, root):
    for variant in ("load-balanced", "equal-tension", "omitted", "typo", "unsupported"):
        cfg = json.loads(example.read_text())
        settings = cfg["topology"]["payout_retrieval"]
        out = root / variant
        out.mkdir()
        if variant == "omitted":
            del settings["release_split_policy"]
        elif variant == "unsupported":
            settings["material_transport_enabled"] = False
        else:
            settings["release_split_policy"] = variant
        case = out / "input.json"
        case.write_text(json.dumps(cfg))
        result = subprocess.run([str(exe), "--case-config", str(case), "--output", str(out)],
                                capture_output=True, text=True)
        if variant in ("typo", "unsupported"):
            if result.returncode == 0 or "release_split_policy" not in result.stderr:
                raise ValueError(f"expected a policy error: {result.stderr}")
        else:
            if result.returncode:
                raise RuntimeError(result.stderr)
            check(out, "equal-tension" if variant == "omitted" else variant)
    for name in ("summary_history.csv", "edges_history.csv", "nodes_history.csv", "summary.json"):
        if not filecmp.cmp(root/"omitted"/name, root/"equal-tension"/name, shallow=False):
            raise ValueError(f"omitted and equal-tension differ: {name}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("exe", type=Path)
    p.add_argument("example", type=Path)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(args.exe.resolve(), args.example, Path(tmp))
