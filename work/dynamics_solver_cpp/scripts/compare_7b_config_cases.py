from __future__ import annotations

import csv
import json
import math
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
EXE = ROOT / "work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe"
CASE_DIR = ROOT / "work/dynamics_solver_cpp/cases/7b_config_equivalence"
RUN_DIR = ROOT / "work/dynamics_solver_cpp/run_7b_config_equivalence"
OUT_CSV = ROOT / "outputs/7b_case_config_equivalence.csv"
OUT_MD = ROOT / "outputs/7b_case_config_equivalence_report.md"


CASES = [
    {
        "name": "basic_current",
        "config": CASE_DIR / "basic_current.json",
        "cli": [
            "--element-model", "der-axial",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.01",
            "--t-end", "20",
            "--history-interval", "200",
            "--current-x", "0.5",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--damping", "4",
        ],
    },
    {
        "name": "sinusoidal_tow",
        "config": CASE_DIR / "sinusoidal_tow.json",
        "cli": [
            "--element-model", "der-axial",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.01",
            "--t-end", "20",
            "--history-interval", "200",
            "--boundary", "prescribed-motion",
            "--tow-motion", "sinusoidal",
            "--tow-amp-x", "0.2",
            "--tow-frequency-hz", "0.05",
            "--tow-phase", "0",
            "--current-x", "0",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--damping", "4",
        ],
    },
    {
        "name": "flat_seabed_friction",
        "config": CASE_DIR / "flat_seabed_friction.json",
        "cli": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "5",
            "--ds", "0.25",
            "--dt", "0.002",
            "--t-end", "30",
            "--history-interval", "500",
            "--initial-geometry", "vertical-down",
            "--initial-tip-offset-x", "0.1",
            "--seabed-z", "-4.5",
            "--contact-stiffness", "5000",
            "--contact-damping", "80",
            "--seabed-friction",
            "--seabed-static-friction-coefficient", "0.5",
            "--seabed-dynamic-friction-coefficient", "0.3",
            "--seabed-tangential-damping", "5",
            "--seabed-friction-regularization-velocity", "0.01",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "8",
        ],
    },
    {
        "name": "grid_seabed_slope",
        "config": CASE_DIR / "grid_seabed_slope.json",
        "cli": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "10",
            "--ds", "0.25",
            "--dt", "0.002",
            "--t-end", "30",
            "--history-interval", "500",
            "--current-x", "0.3",
            "--seabed-grid", str(CASE_DIR / "grid_slope.txt"),
            "--contact-stiffness", "5000",
            "--contact-damping", "80",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "8",
        ],
    },
    {
        "name": "time_varying_load",
        "config": CASE_DIR / "time_varying_load.json",
        "cli": [
            "--element-model", "der-axial-bending",
            "--integrator", "imex-axial",
            "--compression", "linear",
            "--line-length", "10",
            "--ds", "0.25",
            "--dt", "0.005",
            "--t-end", "120",
            "--history-interval", "200",
            "--current-x", "0.5",
            "--mass-per-length", "1",
            "--wet-weight", "1",
            "--diameter", "0.05",
            "--ea", "100000",
            "--ei", "0.05",
            "--damping", "8",
            "--nodal-force-ramp", "40", "0", "0", "-5", "0", "20", "0", "1",
            "--distributed-force-sine", "4.5", "5.5", "0", "0", "2", "1", "0.25", "0.02", "0",
        ],
    },
]


def run_case(args: list[str]) -> None:
    subprocess.run([str(EXE), *args], cwd=ROOT, check=True)


def read_summary(run_path: Path) -> dict[str, float]:
    with (run_path / "summary.json").open(encoding="utf-8") as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if isinstance(v, (int, float))}


def read_line_metrics(run_path: Path) -> dict[str, float]:
    rows = []
    with (run_path / "line.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rows.append(row)
    tip = rows[-1]
    min_row = min(rows, key=lambda r: float(r["z"]))
    return {
        "tip_x": float(tip["x"]),
        "tip_z": float(tip["z"]),
        "min_z": float(min_row["z"]),
        "min_node": float(rows.index(min_row)),
    }


def read_edge_metrics(run_path: Path) -> dict[str, float]:
    total_length = 0.0
    with (run_path / "edges.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            total_length += float(row["length"])
    return {"total_length": total_length}


def collect_metrics(run_path: Path) -> dict[str, float]:
    summary = read_summary(run_path)
    metrics = {
        "final_time": summary.get("final_time", 0.0),
        "max_tension": summary.get("max_tension", 0.0),
        "max_speed": summary.get("max_speed", 0.0),
        "max_abs_strain": summary.get("max_abs_strain", 0.0),
        "contact_node_count": summary.get("contact_node_count", 0.0),
        "max_contact_penetration": summary.get("max_contact_penetration", 0.0),
        "contact_stick_node_count": summary.get("contact_stick_node_count", 0.0),
        "contact_slip_node_count": summary.get("contact_slip_node_count", 0.0),
        "external_user_force_total_z": summary.get("external_user_force_total_z", 0.0),
    }
    metrics.update(read_line_metrics(run_path))
    metrics.update(read_edge_metrics(run_path))
    return metrics


def compare_metrics(config_metrics: dict[str, float], cli_metrics: dict[str, float]) -> tuple[float, str]:
    max_abs_diff = 0.0
    worst_key = ""
    for key, config_value in config_metrics.items():
        cli_value = cli_metrics[key]
        diff = abs(config_value - cli_value)
        if diff > max_abs_diff:
            max_abs_diff = diff
            worst_key = key
    return max_abs_diff, worst_key


def main() -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for case in CASES:
        name = case["name"]
        config_out = RUN_DIR / f"{name}_config"
        cli_out = RUN_DIR / f"{name}_cli"
        run_case(["--case-config", str(case["config"]), "--output", str(config_out)])
        run_case([*case["cli"], "--output", str(cli_out)])
        config_metrics = collect_metrics(config_out)
        cli_metrics = collect_metrics(cli_out)
        max_abs_diff, worst_key = compare_metrics(config_metrics, cli_metrics)
        rows.append({
            "case": name,
            "config_output": str(config_out.relative_to(ROOT)),
            "cli_output": str(cli_out.relative_to(ROOT)),
            "max_abs_diff": max_abs_diff,
            "worst_key": worst_key,
            "pass": max_abs_diff <= 1e-10,
        })

    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    with OUT_MD.open("w", encoding="utf-8") as f:
        f.write("# 7B 配置文件输入等价性对比报告\n\n")
        f.write("本报告比较 5 个代表性算例的配置文件输入与等价命令行输入结果。\n\n")
        f.write("| 算例 | 最大绝对差 | 差异字段 | 结论 |\n")
        f.write("| --- | ---: | --- | --- |\n")
        for row in rows:
            verdict = "通过" if row["pass"] else "失败"
            f.write(
                f"| {row['case']} | {row['max_abs_diff']:.3e} | {row['worst_key']} | {verdict} |\n"
            )
        f.write("\n## 覆盖能力\n\n")
        f.write("- 基础来流与线缆材料参数\n")
        f.write("- 正弦拖点运动边界\n")
        f.write("- 平面海床接触与摩擦\n")
        f.write("- 规则网格海床\n")
        f.write("- 7A-3 ramp/sine 时间变化外载荷\n")

    failed = [row for row in rows if not row["pass"]]
    if failed:
        raise SystemExit(f"config equivalence failed for {len(failed)} case(s)")
    print(f"wrote {OUT_MD}")


if __name__ == "__main__":
    main()
