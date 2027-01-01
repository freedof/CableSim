"""F25-3c.2: exercise the public solver with tabulated uniform and section properties."""
import argparse
import filecmp
from pathlib import Path
from tempfile import TemporaryDirectory

from run_case_axial_curve import REFERENCE, reference_case, run_case
from run_case_axial_curve_dynamics import check, near, read_json, rows, single_edge, solve, table, trajectory


MODELS = ("centerline-lumped", "der-axial", "der-axial-bending")


def select_model(cfg, element):
    cfg["model"]["element"] = element
    if element == "centerline-lumped":
        cfg["model"]["mass_discretization"] = "lumped"
    if element == "der-axial-bending":
        cfg["line"]["EI"] = .02
    return cfg


def series(element, count, base_table=True):
    """Preload each half to 250 N. The interface is at material 5 m, not x=5 m."""
    cfg = select_model(single_edge(force=250., dt=.001, end=.02), element)
    h = 10./count
    x = [min(j*h, 5.)*1.02 + max(0., j*h-5.)*1.025 for j in range(count+1)]
    cfg["geometry"] = dict(line_length=10., ds=h*1.03,
                           initial=dict(kind="polyline", rest_mode="specified",
                                        rest_lengths=[h]*count, positions=[[s, 0, 0] for s in x]))
    cfg["loads"]["nodal_forces"][0]["node"] = count
    line = cfg["line"]
    if base_table:
        materials = [dict(name="linear", EA=10000.), dict(name="rope")]
    else:
        materials = [dict(name="linear"), dict(name="rope", EA=line["EA"])]
        line["EA"] = 10000.
    line.update(materials=materials, sections=[dict(end=5., material="rope"), dict(end=10., material="linear")])
    return cfg


def check_series(solver, root, element):
    for count in (2, 10, 20):
        cfg = series(element, count)
        result, history = solve(solver, root / f"series_{count}", cfg)
        for r in history:
            near(float(r["axial_energy_J"]), 5.*(2.25+3.125), "series energy")
        edges = list(rows(result / "edges_history.csv"))
        check(len(edges) == count*len(history), "missing section edges")
        for r in edges:
            near(float(r["tension"]), 250., "series force")
            near(float(r["strain"]), .02 if int(r["edge"]) < count//2 else .025, "section strain")
        for r in rows(result / "nodes_history.csv"):
            near(float(r["vx"]), 0., "series drift", 1e-10)
            if int(r["node"]) == count//2:
                near(float(r["x"]), 5.1, "interface position")
            if int(r["node"]) == count:
                near(float(r["x"]), 10.225, "end position")
        exported = read_json(result / "case.json")["line"]
        check(exported["sections"] == cfg["line"]["sections"], "interface moved")
        check({m["name"]: m["EA"] for m in exported["materials"]} ==
              {"rope": cfg["line"]["EA"], "linear": 10000.}, "lost inherited table or scalar override")
        other, _ = solve(solver, root / f"override_{count}", series(element, count, False))
        for name in ("nodes_history.csv", "edges_history.csv", "summary_history.csv"):
            check(filecmp.cmp(result / name, other / name, shallow=False), "material inheritance mismatch")
    print("PASS", element, "250 N series, 2/10/20 edges, both inheritance directions", flush=True)


def transient(solver, root, element):
    # A / B / C / A: inherited table, scalar override, independent second table, reused A.
    cfg = select_model(reference_case(), element)
    cfg["time"]["t_end"] = .5
    first = table([(0., 0.), (1e-5, 1.), (.0002, 39.)])
    second = table([(0., 0.), (5e-6, 1.), (.0002, 20.5)])
    cfg["line"].update(EA=first, materials=[dict(name="C", EA=second), dict(name="A"),
                                            dict(name="B", EA=80000.)],
                       sections=[dict(end=1.25*(i+1), material=m) for i, m in enumerate("ABCA")])
    result, history = solve(solver, root / "mixed", cfg)
    line = read_json(result / "case.json")["line"]
    check({m["name"]: m["EA"] for m in line["materials"]} ==
          {"A": first, "B": 80000., "C": second}, "section curve output")
    energy = [0.]*len(history)
    reached = set()
    samples = 0
    for row in rows(result / "edges_history.csv"):
        section = int(row["edge"])//5
        e = max(0., float(row["strain"]))
        # Independent construction from each segment slope and area, in reference coordinates.
        limit, k0, k1 = [(1e-5, 1e5, 2e5), (0., 8e4, 8e4),
                         (5e-6, 2e5, 1e5), (1e-5, 1e5, 2e5)][section]
        a, b = min(e, limit), max(e-limit, 0.)
        if b > 0:
            reached.add(section)
        near(float(row["tension"]), k0*a+k1*b, "mixed force")
        energy[int(row["step"])] += .25*(.5*k0*a*a+k0*a*b+.5*k1*b*b)
        samples += 1
    check(samples == 20*len(history) and len(reached) == 4, f"inactive sections: {reached}")
    for row, expected in zip(history, energy):
        near(float(row["axial_energy_J"]), expected, "mixed axial energy")
    # Substitute only the inherited law with explicit equivalent section curves.
    cfg["line"]["EA"] = 100000.
    cfg["line"]["materials"][1]["EA"] = first
    repeat, _ = solve(solver, root / "mixed_explicit", cfg)
    for name in ("edges_history.csv", "nodes_history.csv", "summary_history.csv"):
        check(filecmp.cmp(result / name, repeat / name, shallow=False), "different mixed trajectories")
    print("PASS", element, "mixed A/B/C/A", samples, "samples", flush=True)


def bent_interface(solver, root):
    # Orthogonal edges, EI in series. The same hinge should have the same
    # bending forces as a uniform line with the equivalent rotational compliance.
    cfg = select_model(single_edge(dt=1e-4, end=1e-4), "der-axial-bending")
    cfg["geometry"] = dict(line_length=3., ds=2.1, initial=dict(
        kind="polyline", rest_mode="specified", rest_lengths=[1., 2.],
        positions=[[0, 0, 0], [1.025, 0, 0], [1.025, 0, -2.05]]))
    cfg["line"].update(materials=[dict(name="left", EI=.1), dict(name="right", EA=10000., EI=.4)],
                       sections=[dict(end=1., material="left"), dict(end=3., material="right")])
    result, _ = solve(solver, root / "bent", cfg)
    edges = list(rows(result / "edges_history.csv"))
    near(float(edges[0]["tension"]), 375., "left tension")
    near(float(edges[1]["tension"]), 250., "right tension")
    del cfg["line"]["materials"], cfg["line"]["sections"]
    cfg["line"]["EI"] = 3./(1./.1 + 2./.4)
    uniform, _ = solve(solver, root / "uniform_bend", cfg)
    a, b = [list(rows(p / "nodes_history.csv"))[:3] for p in (result, uniform)]
    check(len(a) == len(b) == 3 and float(a[1]["bending_force"]) > 0, "no bending force")
    for left, right in zip(a, b):
        for key in ("bending_fx", "bending_fy", "bending_fz"):
            near(float(left[key]), float(right[key]), key)
    print("PASS unequal EI hinge, independent axial forces and bending forces")


def section_range(solver, root):
    # The base law is numeric: only the outer section can reject a trial.
    cfg = single_edge(force=2000., end=.6)
    cfg["geometry"]["ds"] = 5.
    cfg["loads"]["nodal_forces"] = [dict(node=2, force=[2000, 0, 0], time_function=dict(
        kind="ramp", t0=0, t1=.4, start_scale=0, end_scale=1))]
    cfg["line"].update(materials=[dict(name="inlet"), dict(name="outer", EA=cfg["line"]["EA"])],
                       EA=10000., sections=[dict(end=5., material="inlet"), dict(end=10., material="outer")])
    result, history = solve(solver, root / "range", cfg, fail="reason=curve_range")
    message = read_json(result / "summary.json")["run_message"]
    check("section=1 material=outer edge=1" in message, message)
    edges = list(rows(result / "edges_history.csv"))
    check(1 < len(history) < 4 and len(edges) == 2*len(history) and
          all(float(r["strain"]) <= .05 for r in edges[1::2]), "range rollback failed")
    for final, saved in zip(rows(result / "edges.csv"), edges[-2:]):
        near(float(final["tension"]), float(saved["tension"]), "saved tension", 1e-3)
    print("PASS section range rollback at", history[-1]["time"], "s")


def check_guards(solver, root):
    cfg = series("der-axial", 2, False)
    cases = [(cfg, "conflicts with --ea", ("--ea", "12000")),
             (cfg, "single --case-config", ("--case-config", root / "extra.json"))]
    for element in MODELS:
        for group, key, value, message in [
            ("model", "imex_axial_nonlinear_enabled", False, "imex_axial_nonlinear_enabled"),
            ("model", "compression", "linear", "tension-only"),
            ("model", "integrator", "semi-implicit-euler", "imex-axial"),
            ("topology", "kind", "payout-retrieval", "fixed length"),
        ]:
            case = series(element, 2, False)
            case.setdefault(group, {})[key] = value
            cases.append((case, message, ()))
    for key, value, message in [("EA", table([(0, 0), (0, 2)]), "material rope: axial curve"),
                                ("EA", table([(0, 0), (.01, 100)]), "material=rope edge=0"),
                                ("EI", .1, "invalid material")]:
        case = series("centerline-lumped", 2, False)
        case["line"]["materials"][1][key] = value
        cases.append((case, message, ()))
    case = series("der-axial", 2)
    case["line"]["sections"][0]["end"] = 4.5
    cases.append((case, "mesh node", ()))
    root.mkdir()
    (root / "extra.json").write_text("{}", encoding="utf-8")
    for cfg, message, cli in cases:
        result = run_case(solver, root, cfg, *cli)
        check(result.returncode and message in result.stderr and not (root / "result").exists(),
              f"expected {message}: {result.stderr}")
    print("PASS", len(cases), "guards", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path)
    parser.add_argument("--table", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = args.output or Path(tmp) / "runs"
        root.mkdir(parents=True)
        check_guards(args.solver, root / "invalid")
        bent_interface(args.solver, root)
        section_range(args.solver, root)
        for element in MODELS:
            path = root / element
            path.mkdir()
            check_series(args.solver, path, element)
            transient(args.solver, path, element)
            if element != "der-axial":
                trajectory(args.solver, path, args.table, select_model(reference_case(), element))


if __name__ == "__main__":
    main()
