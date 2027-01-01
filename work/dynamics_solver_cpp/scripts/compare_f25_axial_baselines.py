"""Capture run_case outputs in a fresh directory; optionally compare to a pre-change capture."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


CASES = Path(__file__).resolve().parents[1] / "cases"


def inputs():
    for name, source in {
        "current": "7b_config_equivalence/basic_current.json",
        "bed": "7b_config_equivalence/flat_seabed_friction.json",
        "loads": "7b_config_equivalence/time_varying_load.json",
        "split": "8a3_release_split/case.json",
        "merge": "8a_retrieval_three_events/case.json",
        "cycle": "f02_uniform_current/three_node_round_trip.json",
        "contact": "f08_normal_contact/single_event_pair.json",
        "sections": "f23_material_sections/two_materials.json",
        "unload": "f18_fixed_wet/still_unload.json",
    }.items():
        yield name, (CASES / source).read_bytes()

    # Controlled variants of the same 7B case, including the first curve-test candidate.
    c = json.loads((CASES / "7b_config_equivalence/basic_current.json").read_bytes())
    c["model"].update(compression="tension-only", imex_axial_nonlinear_enabled=True)
    yield "tension_only", json.dumps(c).encode()
    c["model"].update(element="centerline-lumped", imex_axial_nonlinear_enabled=False)
    yield "lumped", json.dumps(c).encode()
    # Inverted wet weight exercises the compression branch in tests/bilinear_cases.py.
    c = {"time": {"dt": .001, "t_end": .02, "history_interval": 1},
         "geometry": {"line_length": 1, "ds": .5, "initial": {"kind": "vertical-down"}},
         "line": {"EA": 1000, "wet_weight_per_length": -1}}
    for element in ("centerline-lumped", "der-axial", "der-axial-bending"):
        c["model"] = {"element": element + "-bilinear", "compression_ratio": .1,
                      "integrator": "semi-implicit-euler" if element == "centerline-lumped" else "imex-axial"}
        yield element + "_compression", json.dumps(c).encode()

    rod = {"line": {"EA": 1000, "EI": 1, "mass_per_length": 1},
           "time": {"dt": .00001, "t_end": .001},
           "topology": {"kind": "payout-retrieval", "payout_retrieval": {
               "speed": 0, "min_first_edge_length": .1}},
           "geometry": {"material_knots": [0, .5, 1], "initial": {"kind": "greville-samples",
                        "positions": [[s+.01*(s*s-s), 0, 0] for s in (0, .25, .75, 1)],
                        "material_velocities": [[0, 0, 0]] * 4}},
           "output": {"history_interval": 1, "material_bands": [[0, 1]]}}
    for rule in ("two-point-linear", "pointwise", "linear-projection"):
        for compression in (False, True):
            rod["model"] = {"element": "quadratic-rod", "axial_strain": rule}
            if compression:
                rod["model"].update(element="quadratic-rod-bilinear", compression_ratio=.1)
            yield rule + ("_compression" if compression else "_tension"), json.dumps(rod).encode()


def fingerprints(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    reference = args.reference
    if reference:
        expected = json.loads((reference / "manifest.json").read_bytes())
        if fingerprints(reference / "runs") != expected:
            raise SystemExit("Reference inputs or outputs have changed")
    args.output.mkdir(parents=True, exist_ok=False)
    runs = args.output / "runs"
    count = 0
    for name, data in inputs():
        folder = runs / name
        folder.mkdir(parents=True)
        source = folder / "input.json"
        source.write_bytes(data)
        dest = folder / "result"
        subprocess.run([args.solver.resolve(), "--case-config", source.resolve(), "--output", dest.resolve()],
                       cwd=folder, check=True, stdout=subprocess.DEVNULL)
        if not any(dest.glob("*.csv")):
            raise SystemExit("Missing numeric output: " + name)
        count += 1
        print("Captured", name, flush=True)
    actual = fingerprints(runs)
    (args.output / "manifest.json").write_text(json.dumps(actual, indent=2), encoding="utf-8")
    if reference:
        changed = [k for k in sorted(expected.keys() | actual.keys()) if expected.get(k) != actual.get(k)]
        if changed:
            raise SystemExit("Different or missing files:\n" + "\n".join(changed))
    print("MATCH" if reference else "BASELINE", count, "cases,", len(actual)-count, "output files")


if __name__ == "__main__":
    main()
