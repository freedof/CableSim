"""F25-3c.3: fixed wet quadratic rod, pointwise axial material, no topology changes."""
import argparse
from copy import deepcopy
import filecmp
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from run_case_axial_curve import REFERENCE, ROOT
from run_case_axial_curve_dynamics import check, near, read_json, rows, table


def configuration(ea, wet_weight=.1):
    cfg = read_json(ROOT / "cases/f18_fixed_wet/still_unload.json")
    cfg["model"] = dict(element="quadratic-rod", axial_strain="pointwise", mass_discretization="consistent")
    cfg["line"]["EA"] = ea
    cfg["line"]["wet_weight_per_length"] = wet_weight
    cfg["time"].update(dt=.000125, t_end=.4)
    cfg["output"]["history_interval"] = 16
    cfg["loads"]["nodal_forces"] = cfg["loads"]["nodal_forces"][:1]
    cfg["loads"]["nodal_forces"][0]["force"][0] = 4.
    return cfg


def solve(solver, root, cfg, reject=None, overflow=False):
    root.mkdir()
    src, out = root / "input.json", root / "result"
    src.write_text(json.dumps(cfg), encoding="utf-8")
    result = subprocess.run([solver, "--case-config", src, "--output", out], capture_output=True, text=True)
    if reject:
        check(result.returncode and reject in result.stderr and not out.exists(), root.name + ": " + result.stderr)
        return
    check((result.returncode != 0) == overflow, root.name + ": " + result.stderr)
    summary = read_json(out / "summary.json")
    check(summary["completed"] == (not overflow) and read_json(out / "case.json") == cfg, root.name)
    history, shape = list(rows(out / "rod_history.csv")), list(rows(out / "shape.csv"))
    check(len(shape) == 49 * len(history), "incomplete shape history")
    near(float(history[-1]["time_s"]), summary["final_time"], "last accepted frame")
    if isinstance(cfg["line"]["EA"], dict):
        near(float(history[-1]["axial_energy_J"]), summary["axial_energy_J"], "terminal energy")
    if overflow:
        for token in ("trial time_s=", "span=", "material_s=", "strain=", "exceeds maximum", "backtracks="):
            check(token in result.stderr and token in summary["run_message"], result.stderr)
        check(0 < summary["final_time"] < cfg["time"]["t_end"], "invalid rollback time")
        limit = cfg["line"]["EA"]["points"][-1]["force_N"]
        check(max(float(r["tension_N"]) for r in shape) <= limit, "out-of-bounds state exported")
        print("PASS guarded failure:", result.stderr.strip(), "last accepted:", summary["final_time"])
        return
    check(summary["step_count"] == 3200 and len(history) == 201 and summary["final_time"] == .4, root.name)
    for i, h in enumerate(history):
        near(float(h["time_s"]), .002*i, "history time")
        near(float(h["fairlead_tension_N"]), float(shape[49*i]["tension_N"]), "inlet tension")
        if isinstance(cfg["line"]["EA"], dict):
            check(0 <= float(h["axial_energy_J"]) < math.inf, "invalid energy")
    return history, shape


def check_output(history, shape, pairs):
    # A quadratic span is determined by its two ends and its midpoint. Recover
    # the local stretch from the output positions, independently of the C++ basis.
    def response(strain):
        energy = 0.
        if strain <= 0:
            return 0., 0.
        for (e0, f0), (e1, f1) in zip(pairs, pairs[1:]):
            delta = min(strain, e1) - e0
            f = f0 + (f1-f0)*delta/(e1-e0)
            energy += .5*(f0+f)*delta
            if strain <= e1:
                return f, energy
        raise AssertionError("out-of-range output strain")

    for index in (1, 36, 125, 200):
        energy = 0.
        for span in range(6):
            start = index*49 + span*8
            data = shape[start:start+9]
            vectors = [[float(row[k]) for k in ("x", "y", "z")] for row in data[::4]]
            a = [(4*m-3*p-q)*2 for p, m, q in zip(*vectors)]
            b = [(3*q+p-4*m)*2 for p, m, q in zip(*vectors)]

            def sample(z):
                return response(math.hypot(*[(1-z)*u+z*v for u, v in zip(a, b)])-1.)

            for j, row in enumerate(data):
                near(float(row["material"]), (span+j/8)*.5, "material")
                near(float(row["tension_N"]), sample(j/8)[0], "local tension", 2e-8)
            count = 32768 if span == 0 else 8192
            mean = 0.
            for j in range(count):
                f, density = sample((j+.5)/count)
                mean += f/count
                energy += .5*density/count
            if not span:
                near(mean, float(history[index]["first_span_mean_tension_N"]), "span mean", 1e-7)
        near(energy, float(history[index]["axial_energy_J"]), "integrated axial energy", 1e-10)


def verify(solver, root, source, legacy):
    pairs = [(float(row["strain_percent"])/100, float(row["force_N"])) for row in rows(source)]
    cfg = configuration(100000.)
    a, shape_a = solve(solver, root/"scalar", cfg)
    if legacy:
        solve(legacy, root/"previous", cfg)
        for name in ("case.json", "rod_history.csv", "shape.csv", "summary.json"):
            check(filecmp.cmp(root/"previous/result"/name, root/"scalar/result"/name, shallow=False), name)
        print("PASS scalar fixed wet rod: 4 files identical to previous executable")
    cfg["line"]["EA"] = table(pairs)
    b, shape_b = solve(solver, root/"linear", cfg)
    check_output(b, shape_b, pairs)
    pos = max(math.dist([float(x[k]) for k in "xyz"], [float(y[k]) for k in "xyz"])
              for x, y in zip(shape_a, shape_b))
    diff = max(abs(float(x["tension_N"])-float(y["tension_N"])) for x, y in zip(shape_a, shape_b))
    print(f"scalar vs linear: 201 frames x 49 sites, max position={pos:.8g} m, tension={diff:.8g} N")
    check(pos < 1e-9 and diff < .0001, "linear reference mismatch")
    nonlinear = [(0., 0.), (.00002, 2.), (.00004, 6.), (.0001, 24.)]
    h, shape = solve(solver, root/"hardening", configuration(table(nonlinear)))
    check_output(h, shape, nonlinear)
    check(max(float(r["tension_N"]) for r in shape) > 2., "no breakpoint crossing")
    dx = float(b[-1]["tip_x"])-float(h[-1]["tip_x"])
    print(f"linear vs hardening: tip x difference={dx:.8g} m, "
          f"final energy={b[-1]['axial_energy_J']} vs {h[-1]['axial_energy_J']} J")
    check(dx > 1e-6, "material did not change the motion")
    solve(solver, root/"overflow", configuration(table(pairs), 1.), overflow=True)
    wide = nonlinear + [(.001, 294.)]
    wh, ws = solve(solver, root/"wet", configuration(table(wide), 1.))
    check_output(wh, ws, wide)
    print("wet peak inlet N:", max(float(r["fairlead_tension_N"]) for r in wh))
    for name, group, field, value, reason in (
        ("default", "model", "axial_strain", None, "pointwise"),
        ("two_point", "model", "axial_strain", "two-point-linear", "pointwise"),
        ("projection", "model", "axial_strain", "linear-projection", "pointwise"),
        ("compression", "model", "element", "quadratic-rod-bilinear", "tension-only"),
        ("payout", "topology", "kind", "payout-retrieval", "fixed-length"),
        ("sections", "line", "sections", [], "sections"),
        ("bad_table", "line", "EA", table([(0., 0.), (.01, 0.)]), "strictly increase"),
    ):
        bad = deepcopy(cfg)
        if value is None:
            bad[group].pop(field)
        else:
            bad[group][field] = value
        solve(solver, root/name, bad, reject=reason)
    print("PASS pointwise force, energy, step rollback and input guards")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("solver", type=Path)
    parser.add_argument("--legacy-solver", type=Path)
    parser.add_argument("--table", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        verify(args.solver.resolve(), args.output, args.table, args.legacy_solver)
    else:
        with TemporaryDirectory() as folder:
            verify(args.solver.resolve(), Path(folder), args.table, args.legacy_solver)
