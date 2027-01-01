"""Align measured frames, not interpolated peaks, for the two 3 m solvers."""
import csv
import json
import math
from pathlib import Path


def rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def compare(root, shapes=False):
    der, rod = root / "der", root / "quadratic"
    for folder in (der, rod):
        status = json.loads((folder / "summary.json").read_text())
        if not (status["completed"] and abs(status["final_time"] - 70) < 1e-8 and
                status["payout_node_release_count"] == status["payout_node_retrieval_count"] == 0):
            raise ValueError("Not a completed fixed-length run: " + str(folder))
    n = [r for r in rows(der / "nodes_history.csv") if int(r["node"]) == 6]
    e = [r for r in rows(der / "edges_history.csv") if int(r["edge"]) == 0]
    h = list(rows(der / "summary_history.csv"))
    q = list(rows(rod / "rod_history.csv"))
    if not len(n) == len(e) == len(h) == len(q) == 2801:
        raise ValueError("Incomplete or incompatible histories")
    series = []
    for i, (tip, edge, step, spline) in enumerate(zip(n, e, h, q)):
        t = i * .025
        if max(abs(float(r[k])-t) for r,k in ((tip,"time"),(edge,"time"),(step,"time"),(spline,"time_s"))) > 1e-7:
            raise ValueError("Mismatched output time")
        load = 25*min(t/.25,1) - 25*min(max((t-5)/5,0),1)
        # DER reports forces assembled during the preceding step; rod samples at frame time.
        if (abs(float(spline["tip_load_x_N"])-load) > 1e-7 or
                abs(float(step["external_nodal_force_total_x"])-load) > .063 or
                abs(float(spline["wet_weight_z_N"])+3) > 1e-9):
            raise ValueError("Incorrect load schedule or weight")
        row = [t, -float(tip["z"]), -float(spline["tip_z"]), float(edge["tension"]),
               float(spline["first_span_mean_tension_N"]), float(spline["fairlead_tension_N"]), load]
        if not all(math.isfinite(v) for v in row):
            raise ValueError("Nonfinite result")
        series.append(row)
    # Reference: straight unloaded vertical elastic line under uniform submerged weight.
    for j in (1,2):
        assert abs(series[-1][j]-3.00045) < 2e-5
        assert .48 < series[400][j] < .55 and 1.9 < series[800][j] < 2.15
    assert max(abs(series[-1][j]-2.75) for j in (3,4)) < .001
    assert abs(series[-1][5]-3) < .001
    assert max(abs(r[1]-r[2]) for r in series) < .075
    assert max(abs(r[3]-r[4]) for r in series) < 1.
    frames = []
    if shapes:
        # Geometry every 0.125 s, loads and tension use every stored frame (0.025 s).
        frames = [[[], []] for _ in range(561)]
        for j, (path, key) in enumerate([(der/"nodes_history.csv","time"), (rod/"shape.csv","time_s")]):
            for r in rows(path):
                i = round(float(r[key])/.025)
                if i % 5 == 0:
                    frames[i//5][j].append([round(float(r["x"]),7),round(float(r["z"]),7)])
        assert all(len(a)==7 and len(b)==49 for a,b in frames)
    return series, frames


if __name__ == "__main__":
    import sys
    import tempfile
    import subprocess
    import copy
    from run import run
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        run(Path(sys.argv[1]), root)
        compare(root)
        base=json.loads((root/"quadratic/input.json").read_text())
        for mode in ("two-point-linear","pointwise"):
            cfg=copy.deepcopy(base)
            cfg["time"]["t_end"]=.1
            cfg["model"]["axial_strain"]=mode
            inp=root/(mode+".json")
            inp.write_text(json.dumps(cfg))
            subprocess.run([sys.argv[1],"--case-config",str(inp),"--output",str(root/mode)],check=True)
        def trace(path):
            return [float(r["fairlead_tension_N"]) for r in rows(path/"rod_history.csv")][:5]
        legacy=trace(root/"two-point-linear")
        direct=trace(root/"pointwise")
        assert len(legacy)==len(direct)==5 and legacy==trace(root/"quadratic")
        assert all(math.isfinite(x) for x in direct) and max(abs(a-b) for a,b in zip(direct,legacy))>1e-9
        for label in ("current", "interior", "transport"):
            cfg=copy.deepcopy(base)
            if label=="current":
                cfg["environment"]["water"]["current"]["velocity"][0]=.02
                message="still water only"
            elif label=="interior":
                cfg["loads"]["nodal_forces"][0]["node"]=3
                message="tip material knot"
            else:
                cfg["topology"]["payout_retrieval"]={"speed":.1}
                message="unsupported quadratic case field"
            inp=root/(label+".json")
            inp.write_text(json.dumps(cfg))
            attempt=subprocess.run([sys.argv[1],"--case-config",str(inp),"--output",str(root/label)],
                                   capture_output=True,text=True)
            assert attempt.returncode != 0 and message in attempt.stderr, (label,attempt.stderr)
