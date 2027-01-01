"""Exercise the four public variants, their sign conventions and legacy limits."""
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path


def rows(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def close(a, b):
    if not math.isclose(float(a), float(b), rel_tol=1e-8, abs_tol=1e-10):
        raise AssertionError((a, b))


def main(exe, root):
    source, out = root/"input.json", root/"out"

    def run(cfg, expected_error=None):
        source.write_text(json.dumps(cfg), encoding="utf8")
        p = subprocess.run([exe, "--case-config", source, "--output", out], capture_output=True, text=True)
        if expected_error is None:
            if p.returncode:
                raise AssertionError(p.stderr)
        elif not p.returncode or expected_error not in p.stderr:
            raise AssertionError((expected_error, p.returncode, p.stderr))

    for element in ("centerline-lumped", "der-axial", "der-axial-bending"):
        cfg = {"time": {"dt": .001, "t_end": .02, "history_interval": 1},
               "geometry": {"line_length": 1, "ds": .5, "initial": {"kind": "vertical-down"}},
               "model": {"element": element+"-bilinear",
                         "integrator": "semi-implicit-euler" if element=="centerline-lumped" else "imex-axial"},
               "line": {"EA": 1000, "wet_weight_per_length": -1}}
        model = cfg["model"]
        run(cfg, "compression_ratio")
        for r in (0., .1, 1.):
            model["compression_ratio"] = r
            run(cfg)
            trace = rows(out/"edges_history.csv")
            assert any(float(row["strain"]) < -1e-6 for row in trace)
            for row in trace:
                e = float(row["strain"])
                force = 1000*e*(r if e < 0 else 1)
                close(row["axial_force_N"], force)
                close(row["tension"], max(0, force))
            summary = json.loads((out/"summary.json").read_text())
            close(summary["compression_ratio"], r)
            end = rows(out/"edges.csv")
            close(summary["axial_energy_J"], sum(.5*float(row["axial_force_N"])*float(row["strain"])*
                                                  float(row["rest_length"]) for row in end))
            if r == .1:
                # Same nonzero-pressure trajectory with the model chosen on the CLI.
                cfg["model"] = {"integrator": model["integrator"]}
                source.write_text(json.dumps(cfg), encoding="utf8")
                subprocess.run([exe, "--case-config", source, "--output", out, "--element-model",
                                element+"-bilinear", "--compression-ratio", str(r)], check=True, capture_output=True)
                assert rows(out/"edges_history.csv") == trace
                cfg["model"] = model
            if r in (0., 1.):
                nodes = (out/"nodes_history.csv").read_bytes()
                cfg["model"] = {"element": element, "integrator": model["integrator"],
                                "compression": "linear" if r else "tension-only"}
                run(cfg)
                assert nodes == (out/"nodes_history.csv").read_bytes()
                assert "axial_force_N" not in rows(out/"edges.csv")[0]
                cfg["model"] = model
        model["compression_ratio"] = -1
        run(cfg, "compression_ratio")
        model.update(compression_ratio=.5, compression="linear")
        run(cfg, "conflicts")
        model["element"] = element
        run(cfg, "compression_ratio")

    q = {"model": {"element": "quadratic-rod-bilinear"}, "line": {"EA": 1000, "EI": 1, "mass_per_length": 1},
         "time": {"dt": .00001, "t_end": .00001},
         "topology": {"kind": "payout-retrieval", "payout_retrieval": {"speed": 0, "min_first_edge_length": .1}},
         "geometry": {"material_knots": [0, .5, 1], "initial": {"kind": "greville-samples",
                      "material_velocities": [[0,0,0]]*4}},
         "output": {"history_interval": 1, "material_bands": [[0,1]]}}
    run(q, "compression_ratio")
    for e in (-.01, .01):
        q["geometry"]["initial"]["positions"] = [[x*(1+e),0,0] for x in (0,.25,.75,1)]
        for r in (0., .1, 1.):
            q["model"]["compression_ratio"] = r
            run(q)
            n = e*1000*(r if e<0 else 1.)
            for name in ("bands.csv", "shape.csv"):
                for row in rows(out/name):
                    if float(row["time_s"]) == 0:
                        close(row["axial_force_N"], n)
                        close(row["tension_N"], max(0., n))
            close(rows(out/"rod_history.csv")[0]["axial_J"], .5*n*e)
    # A quadratic position field gives strain 0.02*s-0.01, not a constant span value.
    q["model"]["compression_ratio"] = .1
    q["geometry"]["initial"]["positions"] = [[s+.01*(s*s-s),0,0] for s in (0,.25,.75,1)]
    run(q)
    for row in rows(out/"shape.csv"):
        if float(row["time_s"]) == 0:
            e = .02*float(row["material"])-.01
            close(row["axial_force_N"], 1000*e*(.1 if e<0 else 1.))
    q["model"]["compression_ratio"] = -1
    run(q, "compression")
    q["model"]["compression_ratio"] = .5
    q["environment"] = {}
    run(q, "unsupported quadratic case field")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(sys.argv[1], Path(tmp))
