from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
EXE = ROOT / "work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe"
RUN_DIR = ROOT / "work/dynamics_solver_cpp/run_added_mass_comparison"
OUT_CSV = ROOT / "outputs/added_mass_comparison.csv"
OUT_MD = ROOT / "outputs/added_mass_comparison_report.md"


CASES = [
    {
        "name": "am1_still_water_vertical",
        "purpose": "static baseline / added mass should not act as an external force",
        "args": [
            "--element-model", "der-axial",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--initial-geometry", "vertical-down",
            "--current-x", "0",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.01",
            "--t-end", "20",
            "--history-interval", "100",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--damping", "6",
        ],
    },
    {
        "name": "am2_steady_current_vertical",
        "purpose": "transient lateral response under constant current",
        "args": [
            "--element-model", "der-axial",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--initial-geometry", "vertical-down",
            "--current-x", "0.5",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.01",
            "--t-end", "30",
            "--history-interval", "100",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--damping", "6",
        ],
    },
    {
        "name": "am3_sinusoidal_tow",
        "purpose": "periodic tow-point excitation",
        "args": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--boundary", "prescribed-motion",
            "--tow-motion", "sinusoidal",
            "--tow-amp-x", "0.2",
            "--tow-frequency-hz", "0.1",
            "--current-x", "0",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.01",
            "--t-end", "30",
            "--history-interval", "50",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "6",
        ],
    },
    {
        "name": "am4_time_varying_load",
        "purpose": "isolated inertia response under prescribed ramp/sine loads",
        "args": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.005",
            "--t-end", "20",
            "--history-interval", "50",
            "--current-x", "0.2",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "6",
            "--nodal-force-ramp", "20", "0", "0", "-4", "0", "5", "0", "1",
            "--distributed-force-sine", "1", "3", "0", "0", "1", "1", "0.5", "0.1", "0",
        ],
    },
    {
        "name": "am5_flat_seabed_friction",
        "purpose": "contact/friction behavior with equivalent mass approximation",
        "args": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--initial-geometry", "vertical-down",
            "--initial-tip-offset-x", "0.05",
            "--seabed-z", "-4.5",
            "--contact-stiffness", "5000",
            "--contact-damping", "100",
            "--seabed-friction",
            "--seabed-static-friction-coefficient", "0.5",
            "--seabed-dynamic-friction-coefficient", "0.3",
            "--seabed-friction-regularization-velocity", "0.01",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.001",
            "--t-end", "8",
            "--history-interval", "100",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "8",
        ],
    },
]


SUMMARY_KEYS = [
    "final_time",
    "max_tension",
    "max_speed",
    "max_abs_strain",
    "max_bending_force",
    "max_node_added_mass",
    "contact_node_count",
    "max_contact_penetration",
    "max_contact_force",
    "max_contact_friction_force",
    "contact_stick_node_count",
    "contact_slip_node_count",
]


def run_command(args: list[str]) -> None:
    subprocess.run([str(EXE), *args], cwd=ROOT, check=True)


def read_summary(run_path: Path) -> dict[str, float]:
    with (run_path / "summary.json").open(encoding="utf-8") as f:
        data = json.load(f)
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}


def read_tip(run_path: Path) -> dict[str, float]:
    with (run_path / "line.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    tip = rows[-1]
    return {
        "tip_x": float(tip["x"]),
        "tip_y": float(tip["y"]),
        "tip_z": float(tip["z"]),
        "tip_speed": math.sqrt(float(tip["vx"]) ** 2 + float(tip["vy"]) ** 2 + float(tip["vz"]) ** 2),
    }


def read_history_peaks(run_path: Path) -> dict[str, float]:
    path = run_path / "summary_history.csv"
    if not path.exists():
        return {}
    peaks: dict[str, float] = {}
    peak_times: dict[str, float] = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            time = float(row["time"])
            for key in [
                "max_tension",
                "max_speed",
                "max_contact_force",
                "max_contact_penetration",
                "max_node_added_mass",
            ]:
                if key not in row or row[key] == "":
                    continue
                value = abs(float(row[key]))
                peak_key = f"peak_{key}"
                if peak_key not in peaks or value > peaks[peak_key]:
                    peaks[peak_key] = value
                    peak_times[f"time_of_{peak_key}"] = time
    peaks.update(peak_times)
    return peaks


def collect_metrics(run_path: Path) -> dict[str, float]:
    summary = read_summary(run_path)
    metrics = {key: summary.get(key, 0.0) for key in SUMMARY_KEYS}
    metrics.update(read_tip(run_path))
    metrics.update(read_history_peaks(run_path))
    return metrics


def delta(added: float, baseline: float) -> float:
    return added - baseline


def rel_delta(added: float, baseline: float) -> float:
    denom = abs(baseline)
    if denom < 1e-12:
        return 0.0 if abs(added) < 1e-12 else math.inf
    return (added - baseline) / denom


def run_pair(case: dict[str, object], ca_n: float, ca_t: float) -> dict[str, object]:
    name = str(case["name"])
    args = list(case["args"])
    off_dir = RUN_DIR / f"{name}_off"
    on_dir = RUN_DIR / f"{name}_on"

    run_command([*args, "--output", str(off_dir)])
    run_command([*args, "--added-mass", "--ca-n", str(ca_n), "--ca-t", str(ca_t), "--output", str(on_dir)])

    off = collect_metrics(off_dir)
    on = collect_metrics(on_dir)
    return {
        "case": name,
        "purpose": str(case["purpose"]),
        "baseline_output": str(off_dir.relative_to(ROOT)),
        "added_output": str(on_dir.relative_to(ROOT)),
        "baseline": off,
        "added": on,
    }


def write_outputs(results: list[dict[str, object]], ca_n: float, ca_t: float) -> None:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    scalar_keys = [
        "max_node_added_mass",
        "max_tension",
        "peak_max_tension",
        "max_speed",
        "peak_max_speed",
        "tip_x",
        "tip_z",
        "max_abs_strain",
        "max_contact_penetration",
        "peak_max_contact_force",
        "contact_stick_node_count",
        "contact_slip_node_count",
    ]
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        fieldnames = ["case", "metric", "baseline", "added", "delta", "relative_delta"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for result in results:
            baseline = result["baseline"]
            added = result["added"]
            assert isinstance(baseline, dict)
            assert isinstance(added, dict)
            for key in scalar_keys:
                b = float(baseline.get(key, 0.0))
                a = float(added.get(key, 0.0))
                writer.writerow({
                    "case": result["case"],
                    "metric": key,
                    "baseline": b,
                    "added": a,
                    "delta": delta(a, b),
                    "relative_delta": rel_delta(a, b),
                })

    with OUT_MD.open("w", encoding="utf-8") as f:
        f.write("# Added Mass Comparison Report\n\n")
        f.write(f"Added-mass run: `--added-mass --ca-n {ca_n} --ca-t {ca_t}`.\n\n")
        f.write("The baseline run does not pass `--added-mass`, so added mass is disabled.\n\n")
        f.write("| Case | Purpose | max_node_added_mass | peak max_tension delta | peak max_speed delta | tip x delta | tip z delta | contact force peak delta |\n")
        f.write("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |\n")
        for result in results:
            baseline = result["baseline"]
            added = result["added"]
            assert isinstance(baseline, dict)
            assert isinstance(added, dict)
            f.write(
                "| {case} | {purpose} | {mass:.6g} | {dtension:.6g} | {dspeed:.6g} | {dtx:.6g} | {dtz:.6g} | {dcontact:.6g} |\n".format(
                    case=result["case"],
                    purpose=result["purpose"],
                    mass=float(added.get("max_node_added_mass", 0.0)),
                    dtension=delta(float(added.get("peak_max_tension", 0.0)), float(baseline.get("peak_max_tension", 0.0))),
                    dspeed=delta(float(added.get("peak_max_speed", 0.0)), float(baseline.get("peak_max_speed", 0.0))),
                    dtx=delta(float(added.get("tip_x", 0.0)), float(baseline.get("tip_x", 0.0))),
                    dtz=delta(float(added.get("tip_z", 0.0)), float(baseline.get("tip_z", 0.0))),
                    dcontact=delta(float(added.get("peak_max_contact_force", 0.0)), float(baseline.get("peak_max_contact_force", 0.0))),
                )
            )
        f.write("\n## Outputs\n\n")
        for result in results:
            f.write(f"- `{result['case']}` baseline: `{result['baseline_output']}`\n")
            f.write(f"- `{result['case']}` added: `{result['added_output']}`\n")
        f.write("\nSee `outputs/added_mass_comparison.csv` for metric-level deltas.\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ca-n", type=float, default=1.0)
    parser.add_argument("--ca-t", type=float, default=0.0)
    parser.add_argument("--case", action="append", choices=[str(case["name"]) for case in CASES])
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not EXE.exists():
        raise SystemExit(f"missing executable: {EXE}")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    selected = [case for case in CASES if args.case is None or case["name"] in args.case]
    results = [run_pair(case, args.ca_n, args.ca_t) for case in selected]
    write_outputs(results, args.ca_n, args.ca_t)
    print(f"wrote {OUT_MD}")
    print(f"wrote {OUT_CSV}")


if __name__ == "__main__":
    main()
