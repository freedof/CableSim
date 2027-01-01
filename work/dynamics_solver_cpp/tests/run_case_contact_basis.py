"""F24: CLI checks and the F23-7a.5 valley, with identical loading and terrain."""
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from run_case_static_equilibrium import SOLVER, check, config, near, rows, run, verify_hold


def valley(root, n, density):
    cfg = config(n=n)
    cfg["geometry"]["initial"] = dict(kind="horizontal-x", tip_offset=[.006, 0, 0])
    cfg["loads"] = dict(nodal_forces=[dict(node=n, force=[20., 0., 0.])])
    cfg["environment"]["seabed"] = dict(enabled=True, grid_path="valley.txt")
    if n == 24:
        cfg["output"]["history_interval"] = 1
    normal = (dict(basis="per-reference-length", stiffness_per_length=12000., damping_per_length=0.)
              if density else dict(stiffness=12000.*3/n, damping=0.))
    cfg["contact"] = dict(normal=normal)
    label = ("length" if density else "node") + str(n)
    out = root/label
    if n <= 48:
        support = run(root, label, cfg)
        points, _ = verify_hold(out, interval=cfg["output"]["history_interval"])
    else:
        src = root/(label+".json")
        src.write_text(json.dumps(cfg), encoding="utf-8")
        result = subprocess.run([SOLVER, "--case-config", src, "--output", out, "--static-preview"],
                                capture_output=True, text=True, timeout=90)
        check(result.returncode == 0, (label, result.stderr))
        status = json.loads((out/"summary.json").read_bytes())
        check(status["run_status"] == "preview_ready" and status["step_count"] == 0, label)
        d = status["initialization"]
        check(max(d["max_residual_N"], d["balance_error_N"]) <= 1e-7, d)
        support = d["support_reaction_N"]
        points = rows(out, "nodes_history.csv")
    check(len(points) == n+1, label)
    saved = json.loads((out/"case.json").read_bytes())
    if density:
        check(saved["contact_normal_basis"] == normal["basis"] and "contact_stiffness" not in saved, label)
        near(saved["contact_stiffness_per_length"], 12000.)
    else:
        near(saved["contact_stiffness"], normal["stiffness"])
    total = 0.
    depths = []
    for i, p in enumerate(points):
        depth = max(0., -10.05 + .023*abs(float(p["x"])-1.6) - float(p["z"]))
        depths.append(depth)
        near(float(p["contact_penetration"]), depth, 1e-11)
        length = 3/n * (.5 if density and i in (0, n) else 1.)
        fz = float(p["contact_fz"])
        near(fz, 12000.*length*depth/math.hypot(1., .023))
        total += fz
    near(support[2]+total, 3.)
    check(max(depths) == depths[-1] > 0., label)
    print(label, "contacts", sum(d > 0. for d in depths), "Fz_N", round(total, 9),
          "max_mm", round(max(depths)*1000, 9), "tip_N", points[-1]["contact_fz"], flush=True)
    return max(depths)


def check_inputs(root):
    c = config()
    c["environment"]["seabed"] = dict(enabled=True, z=-13.000425)
    fields = dict(basis="per-reference-length", stiffness_per_length=16000., damping_per_length=10.)
    for i, invalid in enumerate((dict(fields, basis="other"), dict(fields, stiffness=0.),
                                 dict(fields, damping=0.), dict(stiffness_per_length=1.),
                                 dict(basis=fields["basis"]), dict(fields, stiffness_per_length=0.),
                                 dict(fields, damping_per_length=-1.))):
        c["contact"] = dict(normal=invalid)
        run(root, "reject"+str(i), c, "contact.normal")
    c["contact"] = dict(normal=fields)
    run(root, "json", c)
    del c["contact"]
    src = root/"cli.json"
    src.write_text(json.dumps(c), encoding="utf-8")
    cmd = [SOLVER, "--case-config", src, "--contact-basis", fields["basis"],
           "--contact-stiffness-per-length", "16000", "--contact-damping-per-length", "10"]
    subprocess.run(cmd+["--output", root/"cli"], check=True, capture_output=True, timeout=30)
    for name in ("case.json", "nodes_history.csv", "edges_history.csv", "summary.json"):
        check((root/"json"/name).read_bytes() == (root/"cli"/name).read_bytes(), name)
    mixed = subprocess.run(cmd+["--contact-damping", "0", "--output", root/"mixed"],
                           capture_output=True, text=True, timeout=30)
    check(mixed.returncode and "cannot mix" in mixed.stderr and not (root/"mixed").exists(), mixed.stderr)


def main(root):
    check_inputs(root)
    (root/"valley.txt").write_text("-.4 -1 2 2 3 2\n"+"-10.004 -10.050 -10.004 "*2)
    grids = [12, 24, 48, 96, 192]
    if "--extended" in sys.argv:
        grids += [384, 768]
    results = [(valley(root, n, False), valley(root, n, True)) for n in grids]
    for pair, mm in zip(results, (.192127517, .324818857, .515643594)):
        near(pair[0]*1000, mm, 1e-6)
    old, new = zip(*results)
    check(abs(new[-1]-new[-2]) < abs(old[-1]-old[-2]), "valley: last mesh difference")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        main(Path(folder))
