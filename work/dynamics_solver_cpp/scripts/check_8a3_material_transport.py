#!/usr/bin/env python3
"""Audit ALE payout events, post-event peaks and time-discrete balance errors."""

import argparse
import csv
import json
import math
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def analyze(folder, mode, dt, safety, end):
    h = read_csv(folder / "summary_history.csv")
    if abs(float(h[-1]["time"]) - end) > 1e-7:
        raise AssertionError("incomplete run")
    edges = read_csv(folder / "edges_history.csv")
    events = []
    count = 0
    for r in h:
        if int(r["payout_node_release_count"]) > count:
            count = int(r["payout_node_release_count"])
            time = float(r["topology_event_time"])
            row = {"case": folder.name, "mode": mode, "dt": dt, "safety": safety,
                   "event": count, "time": time}
            for key in ("material_momentum_jump", "material_kinetic_energy_jump", "momentum_jump",
                        "kinetic_energy_jump", "elastic_energy_jump", "first_strain_rate_before",
                        "first_strain_rate_after", "second_strain_rate_after"):
                row[key] = float(r["topology_event_" + key])
            for e in range(4):
                window = [v for v in edges if int(v["edge"]) == e and
                          time - 1e-8 <= float(v["time"]) <= time + 0.1]
                peak = max(window, key=lambda v: float(v["tension"]))
                row[f"edge{e}_peak"] = float(peak["tension"])
                row[f"edge{e}_peak_delay"] = float(peak["time"]) - time
                if e == 0:
                    first = window
                    row["event_tension"] = float(window[0]["tension"])
                    row["edge0_increment"] = row["edge0_peak"] - row["event_tension"]
                elif e == 1:
                    second = {v["step"]: v for v in window}
            a = float(first[0]["rest_length"])
            b = float(second[first[0]["step"]]["rest_length"])
            mean_peak = max((a * float(v["tension"]) + b * float(second[v["step"]]["tension"])) / (a + b)
                            for v in first)
            row["parent_material_mean_peak"] = mean_peak
            row["parent_material_mean_increment"] = mean_peak - row["event_tension"]
            row["event_window_max_dt"] = max(float(v["actual_dt"]) for v in h if
                                               time <= float(v["time"]) <= time + 0.1)
            for key in ("material_momentum_balance_error", "material_energy_balance_error"):
                row["final_" + key] = float(h[-1][key]) if mode.startswith("ale") else None
            if mode.startswith("ale"):
                if abs(row["material_momentum_jump"]) > 1e-10 or abs(row["material_kinetic_energy_jump"]) > 1e-10:
                    raise AssertionError("material conservation at release")
                if abs(row["first_strain_rate_before"] - row["first_strain_rate_after"]) > 1e-8:
                    raise AssertionError("material strain-rate continuity")
            if not all(math.isfinite(v) for v in row.values() if isinstance(v, (int, float))):
                raise AssertionError("nonfinite event data")
            events.append(row)
    if count != (3 if end == 32 else 1):
        raise AssertionError("unexpected release count")
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=ROOT / "work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe")
    parser.add_argument("--output", type=Path, default=ROOT / "work/dynamics_solver_cpp/run_8a3_material_transport_closed_audit")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    cases = [("linear", .0025, .35, 12), ("compatible", .0025, .35, 12),
             ("compatible_newton", .0025, .35, 12), ("compatible_consistent_newton", .0025, .35, 12),
             ("ale", .0025, .35, 12), ("ale", .00125, .175, 12),
             ("ale", .000625, .0875, 12), ("ale", .0003125, .04375, 12),
             ("linear", .00125, .175, 32), ("ale", .00125, .175, 32),
             ("ale_current", .00125, .175, 12), ("ale_json", .0025, .35, 12)]
    all_events = []
    for mode, dt, safety, end in cases:
        name = f"{mode}_dt{dt:g}_s{safety:g}_t{end}".replace(".", "p")
        folder = args.output / name
        command = [str(args.exe), "--output", str(folder), "--line-length", "3", "--ds", ".5",
                   "--dt", str(dt), "--t-end", str(end), "--max-steps", "1000000", "--history-interval", "1",
                   "--element-model", "der-axial", "--integrator", "imex-axial", "--initial-geometry", "horizontal-x",
                   "--topology", "payout-retrieval", "--payout-event-substepping", "--payout-event-step-safety", str(safety),
                   "--payout-initial-first-edge-length", ".25", "--payout-min-first-edge-length", ".25",
                   "--payout-speed", ".05", "--payout-speed-ramp", "0", "2", "0", "1",
                   "--wet-weight", "1", "--mass-per-length", ".5", "--ea", "10000", "--damping", "2",
                   "--diameter", ".05", "--cd-n", "1.2", "--cd-t", ".05",
                   "--current-x", ".5" if mode == "ale_current" else "0"]
        if mode.startswith("compatible"):
            command.append("--payout-release-strain-rate-mapping")
            if "newton" in mode:
                command.append("--imex-axial-nonlinear")
            if "consistent" in mode:
                command.append("--consistent-mass")
        elif mode == "ale_json":
            folder.mkdir(parents=True, exist_ok=True)
            config = folder / "input.json"
            config.write_text(json.dumps({"topology": {"payout_retrieval": {"material_transport_enabled": True}}}), encoding="utf-8")
            command.extend(["--case-config", str(config)])
        elif mode.startswith("ale"):
            command.append("--payout-material-transport")
        subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
        events = analyze(folder, mode, dt, safety, end)
        all_events.extend(events)
        for event in events:
            print(json.dumps(event), flush=True)
        if mode == "ale_json":
            other = folder.with_name(name.replace("ale_json_", "ale_", 1))
            for file in ("line.csv", "edges.csv", "nodes_history.csv", "edges_history.csv", "summary_history.csv", "summary.json"):
                if (folder / file).read_bytes() != (other / file).read_bytes():
                    raise AssertionError("JSON equivalence failed: " + file)
    with (args.output / "events.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(all_events[0]))
        writer.writeheader()
        writer.writerows(all_events)
    mesh = subprocess.run([str(args.exe.with_name("dynamics_solver_eighth_stage_material_transport_tests.exe")),
                           "--mesh-scan"], cwd=ROOT, check=True, capture_output=True, text=True)
    (args.output / "mesh.csv").write_text(mesh.stdout, encoding="utf-8")
    print(mesh.stdout, flush=True)
    print("material_transport_audit_ok", flush=True)


if __name__ == "__main__":
    main()
