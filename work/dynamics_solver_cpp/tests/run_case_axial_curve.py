"""F25-3b: replay saved strains through the C++ material only, not through a curve-driven solver."""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "tests/data/f25_linear_reference.csv"


def reference_case():
    cfg = json.loads((ROOT / "cases/7b_config_equivalence/basic_current.json").read_bytes())
    cfg["model"].update(compression="tension-only", imex_axial_nonlinear_enabled=True)
    return cfg


def run_case(solver, root, cfg, *extra):
    source = root / "input.json"
    source.write_text(json.dumps(cfg), encoding="utf-8")
    return subprocess.run([solver, "--case-config", source, "--history-interval", "1",
                           "--output", root / "result", *extra], capture_output=True, text=True)


def verify_legacy_guard(solver, root):
    cfg = reference_case()
    cfg["line"]["EA"] = {"kind": "force-strain-table-v1", "points": [
        {"strain": 0., "force_N": 0.}, {"strain": .01, "force_N": 1000.}]}
    root.mkdir()
    for extra in ((), ("--ea", "100000")):
        result = run_case(solver, root, cfg, *extra)
        if result.returncode == 0 or "EA must be a number" not in result.stderr or (root / "result").exists():
            raise AssertionError("unsupported curve should fail before writing any output: " + result.stderr)
    print("PASS unsupported curve rejected with and without CLI override")


def compare(probe, table, history, ea):
    with history.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 40020:
        raise AssertionError("expected 2001 frames x 20 edges, got " + str(len(rows)))
    queries = "".join(r["strain"] + "\n" for r in rows)
    task = subprocess.run([probe, table], input=queries, capture_output=True, text=True)
    if task.returncode:
        raise AssertionError(task.stderr)
    values = list(csv.DictReader(io.StringIO(task.stdout)))
    if len(values) != len(rows):
        raise AssertionError("incomplete material replay")
    worst = dict(force_N=0., tangent_N=0., energy_J_per_m=0.)
    for i, (row, response) in enumerate(zip(rows, values)):
        e = float(row["strain"])
        if (int(row["step"]), int(row["edge"])) != divmod(i, 20) or float(response["strain"]) != e:
            raise AssertionError("misaligned frame or edge at record " + str(i))
        expected = dict(force_N=float(row["tension"]), tangent_N=ea if e >= 0 else 0.,
                        energy_J_per_m=.5*ea*max(e, 0.)**2)
        for name, value in expected.items():
            got = float(response[name])
            if not math.isfinite(got) or not math.isclose(got, value, rel_tol=1e-10, abs_tol=1e-12):
                raise AssertionError(f"{name} at record {i}: {got} vs {value}")
            worst[name] = max(worst[name], abs(got-value))
    print("PASS material replay:", len(rows), "samples; max abs errors", worst)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("--table", type=Path, default=REFERENCE)
    parser.add_argument("--history", type=Path, help="optional archived F25-3a per-step edges_history.csv")
    parser.add_argument("--legacy-solver", type=Path, help="archived scalar-only executable for rejection test")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        if args.legacy_solver:
            verify_legacy_guard(args.legacy_solver, root / "guard")
        cfg = reference_case()
        history = args.history
        if history is None:
            run = run_case(args.solver, root, cfg)
            if run.returncode:
                raise AssertionError(run.stderr)
            history = root / "result/edges_history.csv"
        compare(args.probe, args.table, history, cfg["line"]["EA"])


if __name__ == "__main__":
    main()
