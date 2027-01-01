"""Regression and compact evidence for a 2 N fairlead under a 1 N load pulse."""
import argparse
import csv
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import tempfile


FIELDS = ("time", "fairlead_tension", "payout_speed", "payout_deployed_length",
          "external_nodal_force_total_x", "payout_node_release_count", "payout_node_retrieval_count")


def require(ok, description):
    if not ok:
        raise AssertionError(description)


def run(exe, case, name, save):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "input.json"
        out = Path(temp) / "result"
        path.write_text(json.dumps(case))
        subprocess.run([exe, "--case-config", str(path), "--output", str(out)], check=True)
        with (out / "summary_history.csv").open() as stream:
            rows = []
            for r in csv.DictReader(stream):
                sample = {k: float(r[k]) for k in FIELDS}
                # The final partial step can round to the same printed CSV row.
                if not rows or rows[-1] != sample:
                    rows.append(sample)
        if save:
            save.mkdir(exist_ok=True, parents=True)
            (save / (name + "_input.json")).write_text(json.dumps(case, indent=2))
            with (save / (name + ".csv")).open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
        return rows


def within(x, expected, tolerance, label):
    require(abs(x - expected) <= tolerance, f"{label}: got {x}, expected {expected} +/- {tolerance}")


def metrics(rows, locked):
    # All checks use actual axial force, never the filtered controller signal.
    T, u, L = "fairlead_tension", "payout_speed", "payout_deployed_length"
    require(all(math.isfinite(v) for row in rows for v in row.values()), "nonfinite history")
    within(rows[0]["time"], 0, 1e-12, "initial frame")
    within(rows[-1]["time"], 64, 1e-8, "completed")
    for a, b in zip(rows, rows[1:]):
        require(0 < b["time"]-a["time"] <= 0.0101, "history sampling gap")
    for r in rows:
        t = r["time"]
        load = min(1, max(0, t-2)) - min(1, max(0, t-33))
        within(r["external_nodal_force_total_x"], load, 8e-5, "applied pulse")
        if t <= 2:
            within(r[T], 2, 1e-6, "initial equilibrium")
            within(r[u], 0, 1e-9, "unforced actuation")
        if locked:
            within(r[L], 1.36, 1e-8, "locked reference length")
            within(r[u], 0, 1e-10, "locked speed")
    require(rows[-1]["payout_node_release_count"] == rows[-1]["payout_node_retrieval_count"] == 0,
            "unexpected topology event; audit event tensions before accepting")
    result = {}
    for phase, start, ramp_end, end, direction in (("load", 2, 3, 33, 1), ("unload", 33, 34, 64, -1)):
        rr = [r for r in rows if start <= r["time"] < end or (end == 64 and r["time"] == end)]
        extreme = max(rr, key=lambda r: direction*r[T])
        tail = [r for r in rr if r["time"] >= end - 2]
        after = [r for r in rr if r["time"] >= ramp_end]
        outside = [i for i,r in enumerate(after) if abs(r[T] - 2) > 0.02]
        first = outside[-1]+1 if outside else 0
        delay = after[first]["time"]-ramp_end if first < len(after) else None
        result[phase] = dict(extreme_N=extreme[T], extreme_at_s=extreme["time"],
                             recovery_s=delay, last_N=rr[-1][T], last_length_m=rr[-1][L],
                             signed_speed_extreme_m_s=max(rr, key=lambda r: direction*r[u])[u])
        if locked:
            expected = 2 + (200/(200+40*1.36) if direction == 1 else 0)
            for r in tail:
                within(r[T], expected, 0.001, "locked static prediction")
        else:
            require(delay is not None and delay < 28, phase + ": did not sustain 2 +/- 0.02 N")
            within(extreme[T], 2.410 if direction == 1 else 1.588, 0.02, phase+" transient tension")
            within(delay, 11.02, 0.5, phase+" recovery time")
            require(any(direction*r[u] > 0.001 for r in rr if r["time"] <= ramp_end+1),
                    phase + ": incorrect early actuator response")
            expected_length = 1.36 + (1/(40*1.01) if direction == 1 else 0)
            for r in tail:
                within(r[L], expected_length, 0.001, "regulated static length")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe")
    parser.add_argument("case", type=Path)
    parser.add_argument("--save", type=Path, help="keep compact histories, inputs and metrics")
    args = parser.parse_args()
    base = json.loads(args.case.read_text())
    report = {}
    for name in ("closed", "locked", "half_dt"):
        case = deepcopy(base)
        if name == "locked":
            case["topology"]["payout_retrieval"].pop("tension_control")
        if name == "half_dt":
            case["time"]["dt"] /= 2
            case["output"]["history_interval"] *= 2
        report[name] = metrics(run(args.exe, case, name, args.save), name == "locked")
    for phase in ("load", "unload"):
        for field, tol in (("extreme_N", 0.005), ("extreme_at_s", 0.05), ("recovery_s", 0.10)):
            within(report["closed"][phase][field], report["half_dt"][phase][field], tol, phase+" "+field)
    data = json.dumps(report, indent=2, allow_nan=False)
    print(data)
    if args.save:
        (args.save / "metrics.json").write_text(data)


if __name__ == "__main__":
    main()
