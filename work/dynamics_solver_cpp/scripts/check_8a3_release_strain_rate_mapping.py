#!/usr/bin/env python3
"""Compare release velocity maps without assuming that a lower peak is correct."""

import argparse
import csv
import json
import math
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def analyze(folder, mode, dt, safety):
    history = rows(folder / "summary_history.csv")
    event = next(r for r in history if int(r["topology_event_count"]) == 1)
    event_time = float(event["topology_event_time"])
    if abs(float(history[-1]["time"]) - 12.0) > 1e-6:
        raise AssertionError("run did not reach final time")
    if int(history[-1]["payout_node_release_count"]) != 1:
        raise AssertionError("expected one release")
    result = {"mode": mode, "dt": dt, "event_safety": safety, "event_time": event_time}
    result["event_window_max_dt"] = max(float(r["actual_dt"]) for r in history
                                       if event_time <= float(r["time"]) <= event_time + 0.1)
    for name in ("first_strain_rate_before", "first_strain_rate_after",
                 "second_strain_rate_after", "momentum_jump", "kinetic_energy_jump",
                 "elastic_energy_jump", "tracked_energy_jump", "mapped_residual_after_max"):
        result[name] = float(event["topology_event_" + name])
    error = max(abs(result[k] - result["first_strain_rate_before"])
                for k in ("first_strain_rate_after", "second_strain_rate_after"))
    result["strain_rate_error"] = error
    if mode.startswith("compatible") and error > 1e-8:
        raise AssertionError("release strain-rate mismatch")
    if mode == "linear" and error < 0.1:
        raise AssertionError("baseline no longer reproduces the audited mismatch")
    edges = rows(folder / "edges_history.csv")
    for edge in range(4):
        samples = [r for r in edges if int(r["edge"]) == edge and
                   event_time - 1e-8 <= float(r["time"]) <= event_time + 0.1]
        peak = max(samples, key=lambda r: float(r["tension"]))
        result[f"edge{edge}_peak"] = float(peak["tension"])
        result[f"edge{edge}_peak_delay"] = float(peak["time"]) - event_time
    before = [r for r in edges if int(r["edge"]) == 0 and float(r["time"]) < event_time - 1e-8][-1]
    after = next(r for r in edges if int(r["edge"]) == 0 and float(r["time"]) >= event_time - 1e-8)
    result["edge0_pre_sample"] = float(before["tension"])
    result["edge0_at_event"] = float(after["tension"])
    result["peak_increment"] = result["edge0_peak"] - result["edge0_pre_sample"]
    if not all(math.isfinite(v) for v in result.values() if isinstance(v, (int, float))):
        raise AssertionError("nonfinite comparison result")
    snapshot = json.loads((folder / "case.json").read_text(encoding="utf-8-sig"))
    if snapshot["payout_release_strain_rate_mapping_enabled"] != mode.startswith("compatible"):
        raise AssertionError("mapping option did not reach solver output")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=ROOT / "work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe")
    parser.add_argument("--output", type=Path, default=ROOT / "work/dynamics_solver_cpp/run_8a3_release_strain_rate_mapping")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for dt, safety in ((0.005, 0.35), (0.0025, 0.35), (0.0025, 0.175)):
        for mode in ("linear", "compatible", "compatible_smoothed", "compatible_json"):
            folder = args.output / (mode + "_dt" + str(dt).replace(".", "p") +
                                    "_safety" + str(safety).replace(".", "p"))
            command = [str(args.exe), "--output", str(folder),
                       "--line-length", "3", "--ds", "0.5", "--dt", str(dt), "--t-end", "12",
                       "--max-steps", "200000", "--history-interval", "1",
                       "--element-model", "der-axial", "--integrator", "imex-axial",
                       "--initial-geometry", "horizontal-x", "--topology", "payout-retrieval",
                       "--payout-initial-first-edge-length", "0.2", "--payout-min-first-edge-length", "0.25",
                       "--payout-speed", "0.05", "--payout-speed-ramp", "0", "2", "0", "1",
                       "--payout-event-substepping", "--payout-event-step-safety", str(safety),
                       "--wet-weight", "1", "--mass-per-length", "0.5",
                       "--ea", "10000", "--damping", "2", "--current-x", "0",
                       "--current-y", "0", "--current-z", "0"]
            if mode == "compatible_json":
                folder.mkdir(parents=True, exist_ok=True)
                config = folder / "input.json"
                config.write_text(json.dumps({"topology": {"payout_retrieval": {
                    "release_strain_rate_mapping_enabled": True}}}), encoding="utf-8")
                command.extend(["--case-config", str(config)])
            elif mode.startswith("compatible"):
                command.append("--payout-release-strain-rate-mapping")
            if mode.endswith("smoothed"):
                command.append("--payout-event-residual-smoothing")
            subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
            result = analyze(folder, mode, dt, safety)
            if mode == "compatible_json":
                reference = next(r for r in results if r["mode"] == "compatible" and
                                 r["dt"] == dt and r["event_safety"] == safety)
                if any(value != reference[key] for key, value in result.items() if key != "mode"):
                    raise AssertionError("CLI and JSON mapping results differ")
                cli_folder = folder.with_name(folder.name.replace("compatible_json_", "compatible_", 1))
                for name in ("nodes_history.csv", "edges_history.csv", "summary_history.csv",
                             "line.csv", "edges.csv", "summary.json"):
                    if (folder / name).read_bytes() != (cli_folder / name).read_bytes():
                        raise AssertionError("CLI and JSON full output differs: " + name)
            results.append(result)
            print(json.dumps(result), flush=True)
    with (args.output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    print("release_strain_rate_comparison_ok", flush=True)


if __name__ == "__main__":
    main()
