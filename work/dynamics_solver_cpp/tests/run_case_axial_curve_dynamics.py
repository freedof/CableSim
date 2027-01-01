"""F25-3c: run the same fixed-length DER case with scalar and tabulated materials."""
import argparse
import csv
import filecmp
import json
import math
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from run_case_axial_curve import REFERENCE, reference_case, run_case


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def near(actual, expected, name, absolute=1e-12):
    check(math.isfinite(actual) and math.isclose(actual, expected, rel_tol=1e-10, abs_tol=absolute),
          f"{name}: got {actual}, expected {expected}")


def table(pairs):
    return {"kind": "force-strain-table-v1",
            "points": [{"strain": e, "force_N": f} for e, f in pairs]}


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        yield from csv.DictReader(file)


def read_json(path):
    return json.loads(path.read_bytes())


def solve(solver, root, cfg, *extra, fail=None):
    root.mkdir()
    result = run_case(solver, root, cfg, *extra)
    output = root / "result"
    summary = read_json(output / "summary.json")
    check((result.returncode == 0) == (fail is None) and summary["completed"] == (fail is None),
          f"{root.name}: {result.stderr} {summary['run_message']}")
    if fail is not None:
        check(fail in summary["run_message"], summary["run_message"])
    check(read_json(output / "case.json")["line"]["EA"] == cfg["line"]["EA"], "lost line.EA in output")
    history = list(rows(output / "summary_history.csv"))
    check(len(history) == summary["step_count"] + 1, "wrong history length")
    for i, row in enumerate(history):
        check(int(row["step"]) == i, "missing, duplicate or unaccepted step")
        if i:
            check(0 <= float(row["axial_residual_N"]) < float(row["axial_tolerance_N"]) < math.inf,
                  f"{root.name}: invalid residual at step {i}")
    if isinstance(cfg["line"]["EA"], dict) or any(isinstance(p.get("EA"), dict)
                                                 for p in cfg["line"].get("materials", [])):
        near(summary["axial_energy_J"], float(history[-1]["axial_energy_J"]), "terminal energy")
    return output, history


def trajectory(solver, root, source, cfg=None):
    cfg = reference_case() if cfg is None else cfg
    constant, a = solve(solver, root / "constant", cfg, "--axial-diagnostics")
    cfg["line"]["EA"] = table((float(r["strain_percent"])/100, float(r["force_N"])) for r in rows(source))
    linear, b = solve(solver, root / "linear", cfg)
    check(len(a) == len(b) == 2001 and float(b[-1]["time"]) == 20., "incomplete 20 s run")
    errors = [dict(step=i, time=r["time"], position_m=0., velocity_m_s=0., strain=0., tension_N=0.,
                   axial_energy_J=abs(float(r["axial_energy_J"])-float(s["axial_energy_J"])))
              for i, (r, s) in enumerate(zip(a, b))]
    peak = 0.
    linear_energy = [0.]*len(b)
    for kind, count in (("node", 21), ("edge", 20)):
        filename = kind + "s_history.csv"
        records = 0
        for index, (r, s) in enumerate(zip_longest(rows(constant / filename), rows(linear / filename))):
            check(r is not None and s is not None, "different history lengths")
            frame, idx = divmod(index, count)
            for item in (r, s):
                check((int(item["step"]), int(item[kind])) == (frame, idx) and
                      item["time"] == a[frame]["time"] == b[frame]["time"], "misaligned sample")
            err = errors[frame]
            if kind == "node":
                for key, fields in (("position_m", ("x", "y", "z")), ("velocity_m_s", ("vx", "vy", "vz"))):
                    delta = math.dist([float(r[f]) for f in fields], [float(s[f]) for f in fields])
                    check(math.isfinite(delta), key)
                    err[key] = max(err[key], delta)
            else:
                strain = float(s["strain"])
                tension = float(s["tension"])
                near(tension, 100000*max(0., strain), "linear table force")
                linear_energy[frame] += float(s["rest_length"])*5e4*max(0., strain)**2
                peak = max(peak, tension)
                err["strain"] = max(err["strain"], abs(strain-float(r["strain"])))
                err["tension_N"] = max(err["tension_N"], abs(tension-float(r["tension"])))
            records += 1
        check(records == count*len(a), "incomplete " + filename)
    worst = {key: max(row[key] for row in errors) for key in list(errors[0])[2:]}
    with (root / "frame_errors.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=errors[0])
        writer.writeheader()
        writer.writerows(errors)
    for row, expected in zip(b, linear_energy):
        near(float(row["axial_energy_J"]), expected, "linear table energy")
    changes = [r["step"] for r, s in zip(a, b) if r["axial_corrections"] != s["axial_corrections"]]
    print("linear limit, peak N", peak, "max differences", worst, "iteration changes", changes[:10], flush=True)
    # Independent trajectories can stop one correction apart. Keep a separate
    # sub-microNewton trajectory check from the same-strain analytic checks above.
    if cfg["line"]["EI"] > 0:
        bending = max(float(r["max_bending_force"]) for r in b)
        check(bending > 1e-6 and peak > 0, "bending case inactive")
        print("peak bending force N", bending, flush=True)
    else:
        check(5.98 < peak < 5.99, "unexpected peak tension")
    check(worst["position_m"] < 1e-9 and worst["velocity_m_s"] < 1e-8 and
          worst["tension_N"] < 1e-6 and worst["strain"] < 1e-11 and worst["axial_energy_J"] < 1e-10,
          "linear limit trajectory changed")
    # With only the endpoints there are no intermediate knot roundoff effects.
    points = cfg["line"]["EA"]["points"]
    cfg["line"]["EA"]["points"] = [points[0], points[-1]]
    two, _ = solve(solver, root / "endpoints", cfg)
    for name in ("nodes_history.csv", "edges_history.csv", "summary_history.csv"):
        check(filecmp.cmp(two / name, constant / name, shallow=False), "two-point mismatch: " + name)
    print("PASS two-point full histories identical")
    # Same water and geometry, but twice the incremental stiffness above 2 N.
    cfg["line"]["EA"] = table([(0., 0.), (2e-5, 2.), (2e-4, 38.)])
    stiff, c = solve(solver, root / "stiffening", cfg)
    check(len(c) == len(b), "incomplete stiffening trajectory")
    energy = [0.]*len(c)
    count = 0
    max_strain = 0.
    for row in rows(stiff / "edges_history.csv"):
        e = max(0., float(row["strain"]))
        max_strain = max(e, max_strain)
        x, y = min(e, 2e-5), max(e-2e-5, 0.)
        near(float(row["tension"]), 1e5*x + 2e5*y, "stiffening force")
        energy[int(row["step"])] += float(row["rest_length"])*(5e4*x*x + 2*y + 1e5*y*y)
        count += 1
    for row, expected in zip(c, energy):
        near(float(row["axial_energy_J"]), expected, "integrated energy")
    difference = max(math.dist([float(r[k]) for k in "xyz"], [float(s[k]) for k in "xyz"])
                     for r, s in zip_longest(rows(linear / "nodes_history.csv"), rows(stiff / "nodes_history.csv")))
    check(count == 40020 and max_strain > 2e-5 and difference > 1e-6, "curve did not change motion")
    print("stiffening: peak strain", max_strain, "peak N", max(float(r["max_tension"]) for r in c),
          "max position difference m", difference, flush=True)


def single_edge(offset=0., force=0., dt=.2, end=.4):
    cfg = reference_case()
    cfg["line"].update(EA=table([(0, 0), (.01, 100), (.02, 250), (.03, 500), (.05, 1200)]),
                       wet_weight_per_length=0., Cd_n=0., Cd_t=0., damping_per_length=0.)
    cfg["geometry"].update(line_length=10., ds=10.)
    cfg["geometry"]["initial"]["tip_offset"][0] = offset
    cfg["environment"]["water"]["current"]["velocity"] = [0, 0, 0]
    cfg["loads"]["nodal_forces"] = [{"node": 1, "force": [force, 0, 0]}]
    cfg["time"].update(dt=dt, t_end=end)
    return cfg


def check_solver(solver, root):
    scalar = single_edge(.25, 250.)
    scalar["line"]["EA"] = 10000.
    _, baseline = solve(solver, root / "prestrain", scalar, "--axial-diagnostics")
    for r in baseline:
        near(float(r["max_tension"]), 250., "prestrained scalar tension")
        near(float(r["axial_energy_J"]), 31.25, "prestrained scalar energy")
    equilibrium, history = solve(solver, root / "equilibrium", single_edge(.25, 375.))
    for r in history:
        near(float(r["axial_energy_J"]), 38.125, "stored energy")
        near(float(r["max_tension"]), 375., "equilibrium tension")
    for r in rows(equilibrium / "nodes_history.csv"):
        near(float(r["vx"]), 0., "equilibrium velocity")
    # First Newton correction and then the next inertial predictor overshoot 5%.
    # The two implicit solutions are in range (tip inertia = 5 kg).
    output, history = solve(solver, root / "overshoot", single_edge(force=700.))
    previous = base = 0.
    for r in history[1:]:
        extension = (700.-500.+3500.*.3 + 125.*(2*base-previous))/(3500.+125.)
        near(float(r["max_tension"]), 500.+3500.*(extension-.3), "implicit overshoot recovery")
        check(int(r["axial_range_rejections"]) > 0, "expected a rejected trial")
        previous, base = base, extension
    check(all(float(r["strain"]) <= .05 for r in rows(output / "edges_history.csv")), "invalid accepted trial")
    cfg = single_edge(force=2000., end=.6)
    cfg["loads"]["nodal_forces"][0]["time_function"] = dict(kind="ramp", t0=0, t1=.4, start_scale=0, end_scale=1)
    failed, saved = solve(solver, root / "range", cfg, fail="reason=curve_range")
    message = read_json(failed / "summary.json")["run_message"]
    check(all(k in message for k in ("trial_time_s=", "edge=0", "exceeds maximum", "range_rejections=")), message)
    edges = list(rows(failed / "edges_history.csv"))
    check(1 < len(saved) < 4 and len(edges) == len(saved) and
          all(float(r["strain"]) <= .05 for r in edges), "failed step leaked into history")
    near(float(next(rows(failed / "edges.csv"))["tension"]), float(edges[-1]["tension"]), "rollback", 1e-3)
    print("PASS equilibrium, range recovery and rollback:", message)


def cyclic(solver, root):
    # Zero drag, no weight, one free lump of 5 kg. The external force is
    # assembled at the start of each step, not at the exported end time.
    peaks = []
    for level, dt in enumerate((.002, .001, .0005)):
        cfg = single_edge(force=650., dt=dt, end=2.)
        cfg["loads"]["nodal_forces"][0]["time_function"] = dict(
            kind="sine", offset=.5, amplitude=.5, frequency_hz=.5, phase=-math.pi/2)
        output, history = solve(solver, root / f"cycle_{level}", cfg)
        edges = list(rows(output / "edges_history.csv"))
        tips = [r for r in rows(output / "nodes_history.csv") if r["node"] == "1"]
        strains = [float(r["strain"]) for r in edges]
        peak = max(history, key=lambda r: float(r["max_tension"]))
        check(max(strains) > .03 and min(strains) < 0 and max(strains) <= .05, "missing load/slack transition")
        work = 0.
        for i in range(1, len(tips)):
            force = 325.*(1.-math.cos(math.pi*float(tips[i-1]["time"])))
            work += force*(float(tips[i]["x"])-float(tips[i-1]["x"]))
        final = float(history[-1]["axial_energy_J"]) + 2.5*float(tips[-1]["vx"])**2
        peaks.append((float(peak["max_tension"]), float(peak["time"]), work-final))
        print("cycle dt, peak N, time s, work J, final energy J, difference J:", dt, *peaks[-1][:2],
              work, final, work-final, flush=True)
    check(abs(peaks[1][0]/peaks[2][0]-1) <= .01 and abs(peaks[1][1]-peaks[2][1]) <= .002+1e-12,
          "cycle peak not converged")
    check(0 <= peaks[2][2] < peaks[1][2] < peaks[0][2], "work vs energy trend")


def invalid_cases(solver, root):
    cases = [
        (single_edge(.51), "exceeds maximum", ()),
        (single_edge(), "conflicts with --ea", ("--ea", "10000")),
        (single_edge(), "single --case-config", ("--case-config", root / "input.json")),
    ]
    for group, key, value, reason in [
        ("model", "imex_axial_nonlinear_enabled", False, "imex_axial_nonlinear_enabled"),
        ("model", "integrator", "semi-implicit-euler", "imex-axial"),
        ("model", "element", "quadratic-rod", "quadratic-rod"),
        ("model", "compression", "linear", "tension-only"),
        ("line", "EI", 1., "EI=0"),
        ("line", "sections", [], "must be supplied together"),
        ("topology", "kind", "payout-retrieval", "fixed length"),
        ("boundary", "kind", "prescribed-motion", "fixed pinned"),
    ]:
        cfg = single_edge()
        cfg.setdefault(group, {})[key] = value
        cases.append((cfg, reason, ()))
    for key, value, reason in [("kind", "unknown", "line.EA.kind"), ("extra", 42, "only accepts"),
                               ("points", [], "2 to 256")]:
        cfg = single_edge()
        cfg["line"]["EA"][key] = value
        cases.append((cfg, reason, ()))
    for key, value, reason in [("strain", "1", "point 2.strain"), ("force_N", 0., "strictly increase"),
                               ("strain_percent", 1., "point 2")]:
        cfg = single_edge()
        cfg["line"]["EA"]["points"][1][key] = value
        cases.append((cfg, reason, ()))
    cfg = single_edge()
    cfg["environment"]["seabed"]["enabled"] = True
    cases.append((cfg, "without contact", ()))
    root.mkdir()
    for cfg, reason, extra in cases:
        result = run_case(solver, root, cfg, *extra)
        check(result.returncode and reason in result.stderr and not (root / "result").exists(),
              f"expected {reason}: {result.stderr}")
    print("PASS", len(cases), "guards")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path)
    parser.add_argument("--table", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path, help="keep inputs, histories and errors in a fresh directory")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = args.output or Path(tmp) / "runs"
        root.mkdir(parents=True)
        invalid_cases(args.solver, root / "invalid")
        check_solver(args.solver, root)
        trajectory(args.solver, root, args.table)
        cyclic(args.solver, root)


if __name__ == "__main__":
    main()
