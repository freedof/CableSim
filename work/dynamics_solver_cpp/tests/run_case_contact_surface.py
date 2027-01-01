"""F24-2: keep cable, loading and bed fixed; vary only the contact geometry."""
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from run_case_static_equilibrium import SOLVER, check, config, near, rows, run, verify_hold


def terrain_case(root, name, n, surface):
    cfg = config(n=n)
    if name == "flat":
        cfg["environment"]["seabed"] = dict(enabled=True, z=-13.000425)
        normal = dict(stiffness=3000., damping=0.)
    else:
        dz = [-.012, -.008, -.004] if name == "slope" else [-.004, -.050, -.004]
        path = root/(name+".txt")
        path.write_text("-.4 -1 2 2 3 2\n"+" ".join(str(-10+h) for h in dz*2))
        cfg["geometry"]["initial"] = dict(kind="horizontal-x", tip_offset=[.006, 0, 0])
        cfg["loads"] = dict(nodal_forces=[dict(node=n, force=[20., 0., 0.])])
        cfg["environment"]["seabed"] = dict(enabled=True, grid_path=path.name)
        normal = dict(basis="per-reference-length", stiffness_per_length=12000., damping_per_length=0.)
    if surface:
        normal["geometry"] = "surface"
    cfg["contact"] = dict(normal=normal)
    return cfg


def solve(root, name, n, surface):
    label = name+str(n)+("-surface" if surface else "-center")
    out = root/label
    c = terrain_case(root, name, n, surface)
    if n <= 48:
        reaction = run(root, label, c)
        points, _ = verify_hold(out)
    else:
        src = root/(label+".json")
        src.write_text(json.dumps(c), encoding="utf-8")
        result = subprocess.run([SOLVER, "--case-config", src, "--output", out, "--static-preview"],
                                capture_output=True, text=True, timeout=90)
        check(not result.returncode, (label, result.stderr))
        status = json.loads((out/"summary.json").read_bytes())
        check(status["run_status"] == "preview_ready" and status["step_count"] == 0, label)
        d = status["initialization"]
        check(max(d["max_residual_N"], d["balance_error_N"]) <= 1e-7, d)
        reaction = d["support_reaction_N"]
        points = rows(out, "nodes_history.csv")
    metadata = json.loads((out/"case.json").read_bytes())
    check(metadata.get("contact_geometry") == ("surface" if surface else None), label)
    check(len(points) == n+1, label)
    radius = .5*c["line"]["diameter"]
    fx = fz = 0.
    depth = []
    for i, row in enumerate(points):
        x, z = float(row["x"]), float(row["z"])
        if name == "flat":
            h, slope = -13.000425, 0.
        elif name == "slope":
            h, slope = -10.0112+.002*x, .002
        else:
            h, slope = -10.05+.023*abs(x-1.6), .023 if x >= 1.6 else -.023
        scale = math.hypot(1., slope)
        gap = (z-h)/scale - radius if surface else z-h
        d = max(0., -gap)
        depth.append(d)
        k = 3000. if name == "flat" else 12000.*3/n*(.5 if i in (0, n) else 1.)
        near(float(row["contact_penetration"]), d, 1e-11)
        near(float(row["contact_normal_force"]), d*k)
        near(float(row["contact_fx"]), -slope*d*k/scale)
        near(float(row["contact_fz"]), d*k/scale)
        fx += float(row["contact_fx"])
        fz += float(row["contact_fz"])
    near(reaction[0]+fx+(0. if name == "flat" else 20.), 0.)
    near(reaction[2]+fz, 3.)
    contacts = sum(d > 0. for d in depth)
    check(contacts and max(depth) == depth[-1], label)
    print(label, "nodes", contacts, "Fz_N", round(fz, 9), "max_mm", round(1000*max(depth), 9),
          "tip_z_m", points[-1]["z"], flush=True)
    return contacts, fz, depth[-1], float(points[-1]["z"])


def inputs(root):
    bad = terrain_case(root, "flat", 24, True)
    bad["contact"]["normal"]["geometry"] = "unknown"
    run(root, "invalid", bad, "contact.normal.geometry")
    bad["contact"]["normal"]["geometry"] = "surface"
    for i, diameter in enumerate((0., -.02, None)):
        if diameter is None:
            del bad["line"]["diameter"]
        else:
            bad["line"]["diameter"] = diameter
        run(root, "diameter"+str(i), bad, "diameter")
    # CLI overrides and the two JSON modes must reproduce identical histories.
    for kind in ("centerline", "surface"):
        out = root/("cli-"+kind)
        subprocess.run([SOLVER, "--case-config", root/"flat24-center.json", "--contact-geometry", kind,
                        "--output", out], check=True, capture_output=True, timeout=30)
        source = root/("flat24-surface" if kind == "surface" else "flat24-center")
        for path in source.iterdir():
            if path.is_file():
                check(path.read_bytes() == (out/path.name).read_bytes(), (kind, path.name))
    # A flat grid must not change the gap or the direction of support.
    grid = terrain_case(root, "flat", 24, True)
    (root/"flat.txt").write_text("-1 -1 2 2 2 2\n"+"-13.000425 "*4)
    grid["environment"]["seabed"] = dict(enabled=True, grid_path="flat.txt")
    run(root, "flat-grid", grid)
    for name in ("nodes_history.csv", "edges_history.csv"):
        check((root/"flat-grid"/name).read_bytes() == (root/"flat24-surface"/name).read_bytes(), name)


def friction(root):
    c = config()
    c["geometry"]["initial"] = dict(kind="horizontal-x", tip_offset=[-.003, 0., 0.])
    c["boundary"]["tow_point"]["position"][2] = 0.
    c["line"]["diameter"] = .02
    c["environment"]["seabed"] = dict(enabled=True, z=-.01)
    c["contact"] = dict(normal=dict(geometry="surface", stiffness=1024., damping=0.),
                        friction=dict(enabled=True, static_coefficient=.5, dynamic_coefficient=.25))
    for i, pull in enumerate((.04, .07)):
        c["loads"] = dict(nodal_forces=[dict(node=12, force=[0., pull, 0.])])
        run(root, "stick"+str(i), c, "no sticking equilibrium" if i else None)
    for tip in rows(root/"stick0", "nodes_history.csv")[12::13]:
        near(float(tip["contact_normal_force"]), .125)
        near(float(tip["contact_friction_fy"]), -.04)
        check(float(tip["z"]) > -.01, "friction must act above the bed centreline threshold")


def first_touch(root):
    # Slack horizontal line, no drag or added mass. Until impact the free tip
    # falls at 1 N/m / (0.5 kg/m) = 2 m/s^2 from a known clearance.
    for dt in (.00025, .000125):
        for surface in (False, True):
            c = config()
            del c["initialization"]
            c["time"] = dict(dt=dt, t_end=.15, max_steps=round(.15/dt))
            c["output"]["history_interval"] = 1
            c["geometry"] = dict(line_length=1., ds=.1, initial=dict(kind="horizontal-x", tip_offset=[-.02,0,0]))
            c["line"].update(diameter=.02, added_mass_enabled=False, Cd_n=0., Cd_t=0.)
            c["boundary"]["tow_point"]["position"][2] = .02
            c["environment"]["seabed"] = dict(enabled=True, z=0.)
            normal = dict(basis="per-reference-length", stiffness_per_length=12000., damping_per_length=20.)
            if surface:
                normal["geometry"] = "surface"
            c["contact"] = dict(normal=normal)
            label = "drop"+str(dt)+str(surface)
            src, out = root/(label+".json"), root/label
            src.write_text(json.dumps(c), encoding="utf-8")
            subprocess.run([SOLVER, "--case-config", src, "--output", out],
                           check=True, capture_output=True, timeout=30)
            tip = rows(out, "nodes_history.csv")[10::11]
            check(len(tip) == round(.15/dt)+1, label)
            step = next(i for i, p in enumerate(tip) if float(p["contact_normal_force"]) > 0.)
            threshold = .01 if surface else 0.
            check(step > 0 and float(tip[step-1]["z"]) >= threshold > float(tip[step]["z"]), label)
            near(float(tip[step]["time"]), math.sqrt(.02-threshold), dt)
            near(float(tip[step]["contact_penetration"]), threshold-float(tip[step]["z"]), 1e-12)
            print(label, "first_tip_force_s", tip[step]["time"])


def main(root):
    old = solve(root, "flat", 24, False)
    new = solve(root, "flat", 24, True)
    near(old[1], .03947368421)
    near(new[1], .0625)
    inputs(root)
    friction(root)
    first_touch(root)
    for name in ("slope", "valley"):
        grids = [12, 24, 48, 96, 192]
        if "--extended" in sys.argv:
            grids += [384, 768]
        values = []
        for n in grids:
            a = solve(root, name, n, False)
            b = solve(root, name, n, True)
            check(b[0] > a[0] and b[1] > a[1] and b[3] > a[3], (name, n, a, b))
            values.append(b[2])
        check(abs(values[-1]-values[-2]) < abs(values[-2]-values[-3]), name)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        main(Path(folder))
