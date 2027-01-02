#!/usr/bin/env python3
"""Generate a self-contained HTML report for dynamics solver outputs."""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return data


def parse_float(value: str) -> float:
    if value == "":
        return math.nan
    return float(value)


def read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows: list[dict[str, Any]] = []
        for raw in reader:
            row: dict[str, Any] = {}
            for key, value in raw.items():
                if key is None:
                    continue
                text = (value or "").strip()
                try:
                    number = parse_float(text)
                    row[key] = number if math.isfinite(number) else text
                except ValueError:
                    row[key] = text
            rows.append(row)
    return rows


def require_files(input_dir: Path) -> dict[str, Path]:
    files = {
        "case": input_dir / "case.json",
        "summary": input_dir / "summary.json",
        "line": input_dir / "line.csv",
        "edges": input_dir / "edges.csv",
    }
    missing = [str(path) for path in files.values() if not path.exists()]
    if missing:
        raise FileNotFoundError("missing required output files: " + ", ".join(missing))
    return files


def vec_norm(row: dict[str, Any], keys: tuple[str, str, str]) -> float:
    values = [float(row.get(key, 0.0)) for key in keys]
    return math.sqrt(sum(v * v for v in values))


def is_finite_row(row: dict[str, Any]) -> bool:
    for value in row.values():
        if isinstance(value, (float, int)) and not math.isfinite(float(value)):
            return False
    return True


def row_step(row: dict[str, Any]) -> int:
    # A remesh may save two states at the same accepted step and physical time.
    return int(float(row.get("frame_id", row.get("step", 0))))


def make_history(input_dir: Path) -> dict[str, Any]:
    nodes_path = input_dir / "nodes_history.csv"
    edges_path = input_dir / "edges_history.csv"
    summary_path = input_dir / "summary_history.csv"
    if not nodes_path.exists() or not edges_path.exists():
        return {"available": False, "frames": [], "summary": []}

    node_rows = read_csv(nodes_path)
    edge_rows = read_csv(edges_path)
    summary_rows = read_csv(summary_path) if summary_path.exists() else []
    nodes_by_step: dict[int, list[dict[str, Any]]] = {}
    edges_by_step: dict[int, list[dict[str, Any]]] = {}
    summary_by_step: dict[int, dict[str, Any]] = {}

    for row in node_rows:
        nodes_by_step.setdefault(row_step(row), []).append(row)
    for row in edge_rows:
        edges_by_step.setdefault(row_step(row), []).append(row)
    for row in summary_rows:
        summary_by_step[row_step(row)] = row

    frames: list[dict[str, Any]] = []
    for step in sorted(set(nodes_by_step) & set(edges_by_step)):
        nodes = sorted(nodes_by_step[step], key=lambda item: int(float(item.get("node", 0))))
        edges = sorted(edges_by_step[step], key=lambda item: int(float(item.get("edge", 0))))
        time = float(nodes[0].get("time", edges[0].get("time", 0.0))) if nodes and edges else 0.0
        frames.append({
            "step": int(nodes[0].get("step", step)),
            "time": time,
            "line": nodes,
            "edges": edges,
            "summary": summary_by_step.get(step, {}),
        })

    return {
        "available": bool(frames),
        "frames": frames,
        "summary": summary_rows,
        "files": {
            "nodes": nodes_path.name,
            "edges": edges_path.name,
            "summary": summary_path.name if summary_path.exists() else "",
        },
    }


def make_payout_history(case: dict[str, Any], history: dict[str, Any]) -> dict[str, Any]:
    if str(case.get("topology", "")) != "PayoutRetrieval" or not history.get("available"):
        return {"available": False, "points": []}

    points: list[dict[str, Any]] = []
    release_count = 0
    retrieval_count = 0
    previous_node_count: int | None = None
    for frame in history.get("frames", []):
        node_count = len(frame.get("line", []))
        if previous_node_count is not None:
            delta = node_count - previous_node_count
            release_count += max(delta, 0)
            retrieval_count += max(-delta, 0)
        previous_node_count = node_count

        edges = frame.get("edges", [])
        summary = frame.get("summary", {})
        points.append(
            {
                "time": float(frame.get("time", 0.0)),
                "deployed_length": float(summary.get("payout_deployed_length", 0.0)),
                "first_edge_rest_length": float(summary.get("payout_first_edge_rest_length", 0.0)),
                "node_count": node_count,
                "release_count": int(summary.get("payout_node_release_count", release_count)),
                "retrieval_count": int(summary.get("payout_node_retrieval_count", retrieval_count)),
                "edge0_tension": float(edges[0].get("tension", 0.0)) if edges else 0.0,
                "edge1_tension": float(edges[1].get("tension", 0.0)) if len(edges) > 1 else 0.0,
                "max_tension": float(summary.get("max_tension", 0.0)),
            }
        )

    return {"available": bool(points), "points": points}


def chart_series(line: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, list[dict[str, float]]]:
    return {
        "speed": [{"x": float(row.get("s", 0.0)), "y": vec_norm(row, ("vx", "vy", "vz"))} for row in line],
        "curvature": [{"x": float(row.get("s", 0.0)), "y": float(row.get("curvature", 0.0))} for row in line],
        "bending_force": [
            {
                "x": float(row.get("s", 0.0)),
                "y": float(row.get("bending_force", vec_norm(row, ("bending_fx", "bending_fy", "bending_fz")))),
            }
            for row in line
        ],
        "contact_force": [
            {
                "x": float(row.get("s", 0.0)),
                "y": float(row.get("contact_force", vec_norm(row, ("contact_fx", "contact_fy", "contact_fz")))),
            }
            for row in line
        ],
        "tension": [{"x": float(edge.get("s_mid", 0.0)), "y": float(edge.get("tension", 0.0))} for edge in edges],
        "strain": [{"x": float(edge.get("s_mid", 0.0)), "y": float(edge.get("strain", 0.0))} for edge in edges],
        "length_error": [
            {"x": float(edge.get("s_mid", 0.0)), "y": float(edge.get("length", 0.0)) - float(edge.get("rest_length", 0.0))}
            for edge in edges
        ],
    }


def make_still_water_overlay(case: dict[str, Any], edges: list[dict[str, Any]]) -> list[dict[str, float]]:
    line_obj = case.get("line", {}) if isinstance(case.get("line", {}), dict) else {}
    current = case.get("current_velocity", [0.0, 0.0, 0.0])
    current_norm = math.sqrt(sum(float(v) * float(v) for v in current)) if isinstance(current, list) else 0.0
    wet_weight = float(line_obj.get("wet_weight_per_length", 0.0))
    line_length = float(case.get("line_length", 0.0))
    if (
        line_obj.get("sections")
        or current_norm > 1e-12
        or wet_weight <= 0.0
        or line_length <= 0.0
        or str(case.get("topology", "FixedLength")) == "PayoutRetrieval"
        or case.get("boundary") == "PrescribedMotion"
    ):
        return []
    return [{"x": float(edge.get("s_mid", 0.0)), "y": wet_weight * (line_length - float(edge.get("s_mid", 0.0)))} for edge in edges]


def regular_grid_tokens(path: Path) -> list[float]:
    tokens: list[float] = []
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.split("#", 1)[0].replace(",", " ")
        for item in line.split():
            tokens.append(float(item))
    return tokens


def resolve_seabed_grid_path(input_dir: Path, grid_path: str) -> Path | None:
    if not grid_path:
        return None
    path = Path(grid_path)
    candidates = [path] if path.is_absolute() else [input_dir / path, Path.cwd() / path, path]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def make_seabed_grid_mesh(input_dir: Path, case: dict[str, Any]) -> dict[str, Any] | None:
    grid_path = str(case.get("seabed_grid_path", "") or "")
    resolved = resolve_seabed_grid_path(input_dir, grid_path)
    if resolved is None:
        return None

    tokens = regular_grid_tokens(resolved)
    if len(tokens) < 6:
        return None
    x0, y0, dx, dy = tokens[0], tokens[1], tokens[2], tokens[3]
    nx, ny = int(round(tokens[4])), int(round(tokens[5]))
    values = tokens[6:]
    if nx < 2 or ny < 2 or len(values) != nx * ny:
        return None

    points: list[dict[str, float]] = []
    for iy in range(ny):
        for ix in range(nx):
            points.append({
                "x": x0 + ix * dx,
                "y": y0 + iy * dy,
                "z": values[iy * nx + ix],
            })
    return {
        "path": str(resolved),
        "x0": x0,
        "y0": y0,
        "dx": dx,
        "dy": dy,
        "nx": nx,
        "ny": ny,
        "points": points,
    }


def make_boundary_info(input_dir: Path, case: dict[str, Any]) -> dict[str, Any]:
    tow = case.get("tow_point_position", [0.0, 0.0, 0.0])
    current = case.get("current_velocity", [0.0, 0.0, 0.0])
    applied_moment = case.get("tow_applied_moment", [0.0, 0.0, 0.0])
    initial_tip_offset = case.get("initial_tip_offset", [0.0, 0.0, 0.0])
    if not isinstance(tow, list) or len(tow) < 3:
        tow = [0.0, 0.0, 0.0]
    if not isinstance(current, list) or len(current) < 3:
        current = [0.0, 0.0, 0.0]
    if not isinstance(applied_moment, list) or len(applied_moment) < 3:
        applied_moment = [0.0, 0.0, 0.0]
    if not isinstance(initial_tip_offset, list) or len(initial_tip_offset) < 3:
        initial_tip_offset = [0.0, 0.0, 0.0]
    boundary = str(case.get("boundary", "unknown"))
    return {
        "boundary": boundary,
        "tow_point": [float(tow[0]), float(tow[1]), float(tow[2])],
        "fixed_nodes": [0] if boundary == "FixedPoint" else [],
        "current_velocity": [float(current[0]), float(current[1]), float(current[2])],
        "tow_connection": str(case.get("tow_connection", "Pinned")),
        "tow_applied_moment": [float(applied_moment[0]), float(applied_moment[1]), float(applied_moment[2])],
        "initial_tip_offset": [
            float(initial_tip_offset[0]),
            float(initial_tip_offset[1]),
            float(initial_tip_offset[2]),
        ],
        "compression": str(case.get("compression", "TensionOnly")),
        "seabed": {
            "enabled": bool(case.get("seabed_enabled", False)),
            "kind": str(case.get("seabed_kind", "Flat")),
            "z": case.get("seabed_z", None),
            "grid_path": str(case.get("seabed_grid_path", "") or ""),
            "grid": make_seabed_grid_mesh(input_dir, case),
            "contact_stiffness": case.get("contact_stiffness", 0.0),
            "contact_damping": case.get("contact_damping", 0.0),
            "contact_normal_basis": case.get("contact_normal_basis", "per-node"),
            "contact_stiffness_per_length": case.get("contact_stiffness_per_length"),
            "contact_damping_per_length": case.get("contact_damping_per_length"),
            "friction_enabled": bool(case.get("seabed_friction_enabled", False)),
            "friction_coefficient": case.get("seabed_friction_coefficient", 0.0),
            "static_friction_coefficient": case.get("seabed_static_friction_coefficient", 0.0),
            "dynamic_friction_coefficient": case.get("seabed_dynamic_friction_coefficient", 0.0),
            "tangential_damping": case.get("seabed_tangential_damping", 0.0),
            "friction_regularization_velocity": case.get(
                "seabed_friction_regularization_velocity",
                0.0,
            ),
        },
    }


def make_checks(case: dict[str, Any], summary: dict[str, Any], line: list[dict[str, Any]], edges: list[dict[str, Any]], history: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    add("required files", True, "case.json, summary.json, line.csv, edges.csv found")
    if isinstance(case.get("initialization"), dict) and case["initialization"].get("mode") in ("static", "static-still-water"):
        limits, stats = case["initialization"], summary.get("initialization", {})
        passed = (stats.get("mode") == limits["mode"]
                  and stats.get("max_residual_N", math.inf) <= limits.get("force_tolerance_N", 1e-7)
                  and stats.get("balance_error_N", math.inf) <= limits.get("force_tolerance_N", 1e-7)
                  and stats.get("max_update_m", math.inf) <= limits.get("position_tolerance_m", 1e-9))
        add("初始静力平衡", passed, f"迭代 {stats.get('iterations')} 次，"
            f"最大残力 {stats.get('max_residual_N')} N，支反力 {stats.get('support_reaction_N')} N")
    if "run_status" in summary:
        add("run completion", summary.get("run_status") == "completed" and summary.get("completed") is True,
            f"status={summary.get('run_status')}, final_time={summary.get('final_time')}, "
            f"message={summary.get('run_message', '')}")
    add("line rows finite", all(is_finite_row(row) for row in line), f"rows={len(line)}")
    add("edge rows finite", all(is_finite_row(row) for row in edges), f"rows={len(edges)}")
    add("edge/node count", len(edges) == max(0, len(line) - 1), f"edges={len(edges)}, nodes={len(line)}")
    chains = [line] + [frame["line"] for frame in history.get("frames", [])]
    if any(chain and "node_id" in chain[0] for chain in chains):
        def valid_ids(chain):
            ids = [row.get("node_id") for row in chain]
            return (bool(ids) and len(set(ids)) == len(ids) and
                    all(isinstance(i, (int, float)) and 0 <= i <= 2147483647 and i == int(i) for i in ids))

        add("node IDs", all(valid_ids(chain) for chain in chains),
            f"unique non-negative integers per frame, histories={len(chains)-1} plus final")

    edge_connectivity_ok = all(int(edge.get("node_i", -1)) == idx and int(edge.get("node_j", -1)) == idx + 1 for idx, edge in enumerate(edges))
    add("edge connectivity", edge_connectivity_ok, "expected edge e to connect node e -> e+1")

    tensions = [float(edge.get("tension", 0.0)) for edge in edges]
    strains = [float(edge.get("strain", 0.0)) for edge in edges]
    lengths = [float(edge.get("length", 0.0)) for edge in edges]
    rest_lengths = [float(edge.get("rest_length", 0.0)) for edge in edges]
    speeds = [vec_norm(row, ("vx", "vy", "vz")) for row in line]
    max_speed = max(speeds, default=0.0)

    add("non-negative tension", all(t >= -1e-10 for t in tensions), f"min={min(tensions) if tensions else 0:.6g}")
    add("reasonable strain", all(abs(s) < 0.2 for s in strains), f"max_abs={max((abs(s) for s in strains), default=0):.6g}")
    add("positive edge lengths", all(l > 0.0 and r > 0.0 for l, r in zip(lengths, rest_lengths)), "all length/rest_length > 0")
    add("steady-like speed", (max_speed < 1e-3) == bool(summary.get("steady_like", False)) or max_speed < 1e-3, f"max_speed={max_speed:.6g}, summary steady_like={summary.get('steady_like', False)}")

    tow_connection = str(summary.get("tow_connection_kind", case.get("tow_connection", "Pinned")))
    tow_moment_error = float(summary.get("tow_moment_error", 0.0))
    applied_moment_norm = math.sqrt(
        float(summary.get("tow_applied_moment_x", 0.0)) ** 2
        + float(summary.get("tow_applied_moment_y", 0.0)) ** 2
        + float(summary.get("tow_applied_moment_z", 0.0)) ** 2
    )
    if tow_connection == "AppliedBendingMoment" or applied_moment_norm > 1e-12:
        add("tow moment recovered", tow_moment_error < 1e-6, f"error={tow_moment_error:.6g}, applied_norm={applied_moment_norm:.6g}")

    contact_forces = [float(row.get("contact_force", vec_norm(row, ("contact_fx", "contact_fy", "contact_fz")))) for row in line]
    contact_penetrations = [float(row.get("contact_penetration", 0.0)) for row in line]
    if bool(case.get("seabed_enabled", False)) or any(value > 0.0 for value in contact_forces):
        add("contact force non-negative", all(value >= -1e-12 for value in contact_forces), f"max={max(contact_forces, default=0.0):.6g}")
        add("contact penetration non-negative", all(value >= -1e-12 for value in contact_penetrations), f"max={max(contact_penetrations, default=0.0):.6g}")

    if history.get("available"):
        frames = history.get("frames", [])
        node_counts = {len(frame.get("line", [])) for frame in frames}
        edge_counts = {len(frame.get("edges", [])) for frame in frames}
        times = [float(frame.get("time", 0.0)) for frame in frames]
        add("history frames", len(frames) > 0, f"frames={len(frames)}")
        topology = str(case.get("topology", "FixedLength"))
        if topology == "PayoutRetrieval":
            topology_consistent = all(
                len(frame.get("edges", [])) == max(0, len(frame.get("line", [])) - 1)
                for frame in frames
            )
            add(
                "history dynamic topology",
                topology_consistent,
                f"node_counts={sorted(node_counts)}, edge_counts={sorted(edge_counts)}",
            )
        else:
            add(
                "history shape",
                len(node_counts) == 1 and len(edge_counts) == 1,
                f"node_counts={sorted(node_counts)}, edge_counts={sorted(edge_counts)}",
            )
        add("history time order", all(b >= a for a, b in zip(times, times[1:])), f"first={times[0]:.6g}, last={times[-1]:.6g}" if times else "no frames")

    line_obj = case.get("line", {}) if isinstance(case.get("line", {}), dict) else {}
    current = case.get("current_velocity", [0.0, 0.0, 0.0])
    current_norm = math.sqrt(sum(float(v) * float(v) for v in current)) if isinstance(current, list) else 0.0
    wet_weight = float(line_obj.get("wet_weight_per_length", 0.0))
    line_length = float(case.get("line_length", 0.0))

    if (
        not line_obj.get("sections")
        # A bed reaction carries part of the wet weight; the free-hanging oracle no longer applies.
        and not any(force > 0.0 for force in contact_forces)
        and current_norm < 1e-12
        and wet_weight > 0.0
        and line_length > 0.0
        and str(case.get("topology", "FixedLength")) != "PayoutRetrieval"
        and case.get("boundary") != "PrescribedMotion"
    ):
        errors = [abs(float(edge.get("tension", 0.0)) - wet_weight * (line_length - float(edge.get("s_mid", 0.0)))) for edge in edges]
        add("still-water analytic tension", max(errors, default=0.0) < 1e-3, f"max_error={max(errors, default=0.0):.6g}")

    if current_norm > 0.0:
        if case.get("boundary") != "PrescribedMotion":
            add("current case settled", max_speed < 1e-3, f"max_speed={max_speed:.6g}")
        add("current case in tension", all(t > 0.0 for t in tensions), "all edge tensions > 0")

    return checks


def html_table(rows: list[tuple[str, Any]]) -> str:
    body = []
    for key, value in rows:
        body.append(f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>")
    return "<table>" + "".join(body) + "</table>"


ASSETS = Path(__file__).resolve().parent


def render_html(input_dir: Path, case: dict[str, Any], summary: dict[str, Any], line: list[dict[str, Any]], edges: list[dict[str, Any]], checks: list[dict[str, Any]], history: dict[str, Any], *, presentation=None) -> str:
    payout_history = make_payout_history(case, history)
    data = {
        "presentation": dict({"source": str(input_dir)}, **(presentation or {})),
        "case": case,
        "summary": summary,
        "line": line,
        "edges": edges,
        "checks": checks,
        "series": chart_series(line, edges),
        "still_water_overlay": make_still_water_overlay(case, edges),
        "boundary_info": make_boundary_info(input_dir, case),
        "history": history,
        "payout_history": payout_history,
    }
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    opts = presentation or {}
    note = input_dir.name
    mode = summary.get("initialization", {}).get("mode")
    if mode in ("static", "static-still-water"):
        speed = math.hypot(*case["current_velocity"])
        start = "静水平衡后加载" if mode == "static-still-water" else "静力平衡启动"
        note = f"{start} · 来流 {speed:g} m/s · 标称缆长 {case['line_length']:g} m · 网格 {case['ds']:g} m"
    script = "\n".join((ASSETS / name).read_text(encoding="utf-8") for name in ("replay_scene.js", "replay_ui.js"))
    return ((ASSETS / "replay.html").read_text(encoding="utf-8")
            .replace("__TITLE__", html.escape(opts.get("title", "freedof CableSim · 算例报告")))
            .replace("__NOTE__", html.escape(opts.get("note", note)))
            .replace("__VIEW_JS__", script)
            .replace("__RAW_SUMMARY__", html.escape(json.dumps(summary, ensure_ascii=False, indent=2)))
            .replace("__PAYLOAD__", payload))


def render_report(input_dir: Path, output: Path, *, presentation=None) -> None:
    files = require_files(input_dir)
    case = read_json(files["case"])
    summary = read_json(files["summary"])
    line = read_csv(files["line"])
    edges = read_csv(files["edges"])
    history = make_history(input_dir)
    checks = make_checks(case, summary, line, edges, history)
    document = render_html(input_dir, case, summary, line, edges, checks, history, presentation=presentation)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a self-contained HTML report for solver outputs.")
    parser.add_argument("--input", required=True, type=Path, help="Solver output directory containing case.json/summary.json/line.csv/edges.csv")
    parser.add_argument("--output", required=True, type=Path, help="Output report.html path")
    args = parser.parse_args()

    render_report(args.input, args.output)
    print(f"report written: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
