"""Exercise the actual CLI and frame zero. Analytic solutions belong here, not in the solver."""
from copy import deepcopy
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SOLVER = Path(sys.argv[1]).resolve()
MODELS = ("der-axial", "centerline-lumped", "der-axial-bending", "quadratic-rod")


def config(model="der-axial", n=12):
    c = dict(
        initialization=dict(mode="static"),
        topology=dict(kind="fixed-length"),
        model=dict(element=model, integrator="imex-axial", imex_axial_nonlinear_enabled=True),
        time=dict(dt=.000125, t_end=.05, max_steps=400), output=dict(history_interval=20),
        geometry=dict(initial=dict(kind="vertical-down"), line_length=3., ds=3./n),
        environment=dict(water=dict(rho=1025, current=dict(kind="constant", velocity=[0, 0, 0]))),
        line=dict(mass_per_length=.5, wet_weight_per_length=1., diameter=.02223663881826111,
                  EA=10000., EI=0., Cd_n=1.2, Cd_t=.05, Ca_n=1., Ca_t=0.,
                  added_mass_enabled=True, damping_per_length=0.))
    if model == "quadratic-rod":
        c["model"] = dict(element=model, axial_strain="pointwise", mass_discretization="consistent")
    else:
        c["boundary"] = dict(kind="fixed", tow_point=dict(position=[0, 0, -10]))
    return c


def check(truth, message):
    if not truth:
        raise AssertionError(message)


def near(actual, expected, tol=1e-7):
    check(abs(actual - expected) <= tol, (actual, expected, tol))


def run(root, label, cfg, reject=None):
    src, out = root/(label + ".json"), root/label
    src.write_text(json.dumps(cfg), encoding="utf-8")
    result = subprocess.run([SOLVER, "--case-config", src, "--output", out],
                            capture_output=True, text=True, timeout=30)
    if reject:
        check(result.returncode and reject in result.stderr and not out.exists(), (label, result.stderr))
        return
    check(result.returncode == 0, (label, result.stderr))
    status = json.loads((out/"summary.json").read_bytes())
    check(status["completed"] and status["step_count"] == 400, status)
    mode = cfg.get("initialization", {}).get("mode", "given")
    if mode == "given":
        check("initialization" not in status, status)
        return
    d = status["initialization"]
    check(d["mode"] == mode, (label, mode, d))
    check(0 <= d["iterations"] <= 100 and d["max_update_m"] <= 1e-9, d)
    check(max(d["max_residual_N"], d["balance_error_N"]) <= 1e-7, d)
    return d["support_reaction_N"]


def rows(folder, filename):
    with (folder/filename).open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def verify_hold(out, rod=False, interval=20):
    nodes = rows(out, "shape.csv" if rod else "nodes_history.csv")
    field = "time_s" if rod else "time"
    first = [r for r in nodes if float(r[field]) == 0.]
    frames = 400//interval+1
    check(len(nodes) == len(first)*frames and float(nodes[-1][field]) == .05, "clock or frames")
    for j, row in enumerate(nodes):
        for k in "xyz":
            near(float(row[k]), float(first[j % len(first)][k]), 1e-8)
            if not rod and j < len(first):
                near(float(row["v"+k]), 0., 0.)
    tensions = nodes if rod else rows(out, "edges_history.csv")
    stride = len(first) if rod else len(first)-1
    key = "tension_N" if rod else "tension"
    for j, row in enumerate(tensions):
        near(float(row[key]), float(tensions[j % stride][key]), 1e-6)
    return first, tensions[:stride]


def test_models(root):
    for model in MODELS:
        rod = model == "quadratic-rod"
        c = config(model)
        c["geometry"]["initial"]["kind"] = "horizontal-x"
        reaction = run(root, model, c)
        near(reaction[2], 3.)
        points, edges = verify_hold(root/model, rod)
        near(float(points[-1]["z"])-float(points[0]["z"]), -3.00045)
        near(float(points[-1]["x"]), 0.)
        for row in edges:
            if rod:
                near(float(row["tension_N"]), 3.-float(row["material"]))
            else:
                near(float(row["rest_length"]), .25)
                near(float(row["tension"]), 3.-float(row["s_mid"]))

        # Horizontal tip pull produces real curvature, unlike uniform flow alone.
        c["geometry"]["initial"]["kind"] = "vertical-down"
        c["loads"] = dict(nodal_forces=[dict(node=12, force=[3., 0., 0.])])
        c["line"]["EA"] = dict(kind="force-strain-table-v1", points=[
            dict(strain=e, force_N=p) for e, p in [(0., 0.), (.00035, 3.5), (.01, 196.5)]])
        if model in ("der-axial-bending", "quadratic-rod"):
            c["line"]["EI"] = .1
        force = run(root, model+"-curved", c)
        near(force[0], -3.)
        near(force[2], 3.)
        points, edges = verify_hold(root/(model+"-curved"), rod)
        if rod or model == "der-axial-bending":
            key = "moment_Nm" if rod else "bending_force"
            check(max(abs(float(p[key])) for p in points) > 1e-4, "missing bending")
        else:
            for e in edges:
                tension = math.hypot(3., 3. - float(e["s_mid"]))
                near(float(e["tension"]), tension)
                strain = tension/1e4 if tension < 3.5 else .00035 + (tension-3.5)/2e4
                near(float(e["strain"]), strain, 1e-10)


def test_flow(root):
    for model in MODELS[:3]:
        c = config(model, 24)
        c["environment"]["water"]["current"]["velocity"][1] = -.3
        c["model"]["imex_axial_nonlinear_enabled"] = False
        if model == "der-axial-bending":
            c["line"]["EI"] = .1
        label = model + "-flow"
        run(root, label, c)
        points, edges = verify_hold(root/label)
        near(float(points[-1]["y"]), -2.0196231172382)
        near(float(points[-1]["z"]), -12.218854754504)
        near(float(edges[0]["tension"]), 2.38679879955)


def test_static_still_water(root):
    c = config()
    c["geometry"].update(line_length=10., ds=.5)
    c["line"].update(mass_per_length=1., damping_per_length=1.)
    current = c["environment"]["water"]["current"]["velocity"]

    # Ordinary static equilibrium with no flow is the frame-zero reference.
    near(run(root, "static-calm", c)[2], 10.)
    points, edges = verify_hold(root/"static-calm")
    check(len(points) == 21 and len(edges) == 20, "10 m mesh")
    near(float(points[-1]["z"])-float(points[0]["z"]), -10.005)
    for edge in edges:
        near(float(edge["tension"]), 10.-float(edge["s_mid"]))

    c["initialization"]["mode"] = "static-still-water"
    for label, speed in (("still-start-calm", 0.), ("still-start-flow", .5)):
        current[0] = speed
        reaction = run(root, label, c)
        near(reaction[0], 0.)
        near(reaction[2], 10.)
        saved = json.loads((root/label/"case.json").read_bytes())
        check(saved["initialization"]["mode"] == "static-still-water", label)
        check(saved["current_velocity"] == current, label)
        if speed == 0.:
            initial, initial_edges = verify_hold(root/label)
        else:
            nodes = rows(root/label, "nodes_history.csv")
            initial = [p for p in nodes if float(p["time"]) == 0.]
            initial_edges = [e for e in rows(root/label, "edges_history.csv") if float(e["time"]) == 0.]
            tip = nodes[-1]
            near(float(tip["time"]), .05)
            check(float(tip["x"]) > 1e-4 and float(tip["vx"]) > 0., ("no current response", tip))
        check(len(initial) == len(points) and len(initial_edges) == len(edges), label)
        for p, ref in zip(initial, points):
            for key in ("x", "y", "z", "vx", "vy", "vz"):
                near(float(p[key]), float(ref[key]), 1e-8)
        for e, ref in zip(initial_edges, edges):
            near(float(e["tension"]), float(ref["tension"]))

    # With the same current, ordinary static must already be deflected at t=0.
    c["initialization"]["mode"] = "static"
    current[0] = .5
    reaction = run(root, "static-flow", c)
    points, _ = verify_hold(root/"static-flow")
    check(reaction[0] < 0. and float(points[-1]["x"]) > 1., "static ignored current")


def test_boundary(root):
    c = config(n=24)
    c["environment"]["seabed"] = dict(enabled=True, z=-13.000425)
    c["contact"] = dict(normal=dict(stiffness=3000., damping=0.))
    reaction = run(root, "bed", c)
    points, _ = verify_hold(root/"bed")
    bed_force = (.00045-.000425)/(1./3000.+3./10000.)
    near(float(points[-1]["contact_fz"]), bed_force)
    near(reaction[2], 3.-bed_force)
    c["contact"]["friction"] = dict(enabled=True)
    run(root, "new-contact", c, "new contact without an initial anchor")

    c = config()
    c["loads"] = dict(distributed_forces=[dict(s0=1., s1=2., force_per_length=[0., 0., -1.])],
                      nodal_forces=[dict(node=12, force=[1., 0., 0.], time_function=dict(
                          kind="ramp", t0=.01, t1=.03, start_scale=0., end_scale=1.))])
    near(run(root, "ramp", c)[2], 4.)
    points = rows(root/"ramp", "nodes_history.csv")
    near(float(points[12]["x"]), 0.)
    check(float(points[-1]["x"]) > 1e-5, "dynamic load suppressed")


def verify_preview(root, label, src=None):
    out = root/(label+"-preview")
    subprocess.run([SOLVER, "--case-config", src or root/(label+".json"), "--output", out,
                    "--static-preview"], check=True, capture_output=True, timeout=30)
    summary = json.loads((out/"summary.json").read_bytes())
    full = json.loads((root/label/"summary.json").read_bytes())
    check(summary["run_status"] == "preview_ready" and not summary["completed"], summary)
    check(summary["step_count"] == summary["final_time"] == 0, summary)
    check(summary["initialization"] == full["initialization"], label)
    for name in (["shape.csv"] if (out/"shape.csv").exists() else ["nodes_history.csv","edges_history.csv"]):
        actual = rows(root/label, name)
        check(rows(out, name) == [r for r in actual if float(r.get("time", r.get("time_s")))==0], name)


def test_grid(root):
    c = config(n=24)
    c["environment"]["seabed"] = dict(enabled=True, z=-13.000425)
    c["contact"] = dict(normal=dict(stiffness=3000., damping=0.))
    ref = run(root, "plane", c)
    bed = root/"terrain.dat"
    bed.write_text("-1 -1 2 2 2 2\n" + "-13.000425 "*4)
    c["environment"]["seabed"] = dict(enabled=True, grid_path=bed.name)
    check(run(root, "grid", c) == ref, "flat grid support")
    for name in ["nodes_history.csv", "edges_history.csv"]:
        check((root/"grid"/name).read_bytes() == (root/"plane"/name).read_bytes(), name)
    verify_preview(root, "grid")
    bed.write_text("1 1 2 2 2 2\n" + "-13.000425 "*4)
    run(root, "outside", c, "outside the regular seabed grid")

    # Same terrain and pull, only the line mesh changes. Keep penalty per unit
    # length fixed, as the contact law takes a stiffness per node.
    for name, heights in [("slope", (-.012, -.008, -.004)),
                          ("ridge", (-.025, -.004, -.025)),
                          ("valley", (-.004, -.050, -.004))]:
        bed.write_text("-.4 -1 2 2 3 2\n"+" ".join(str(-10+h) for h in heights*2))
        for n in (12, 24, 48):
            label = name+str(n)
            c = config(n=n)
            if n == 24:
                c["output"]["history_interval"] = 1
            c["geometry"]["initial"] = dict(kind="horizontal-x", tip_offset=[.006, 0, 0])
            c["loads"] = dict(nodal_forces=[dict(node=n, force=[20., 0., 0.])])
            c["environment"]["seabed"] = dict(enabled=True, grid_path=bed.name)
            k = 12000.*3/n
            c["contact"] = dict(normal=dict(stiffness=k, damping=0.))
            support = run(root, label, c)
            points, _ = verify_hold(root/label, interval=c["output"]["history_interval"])
            if n == 24:
                frames = rows(root/label, "nodes_history.csv")
                near(float(frames[n+1]["time"]), .000125, 1e-14)
                for p, first in zip(frames[n+1:2*(n+1)], points):
                    for key in ("contact_fx", "contact_fz", "contact_penetration"):
                        near(float(p[key]), float(first[key]))
            total = [0., 0., 0.]
            contacts = []
            for p in points:
                x, z = float(p["x"]), float(p["z"])
                i = int(x >= 1.6)
                slope = (heights[i+1]-heights[i])/2
                depth = max(0., -10+heights[i]+slope*(x+.4-2*i)-z)
                near(float(p["contact_penetration"]), depth, 1e-11)
                if depth:
                    contacts.append(x)
                fz = k*depth/math.hypot(1., slope)
                for j, comp in enumerate((-slope*fz, 0., fz)):
                    value = float(p["contact_f"+"xyz"[j]])
                    near(value, comp)
                    total[j] += value
            check(contacts, label)
            for j, load in enumerate((20., 0., -3.)):
                near(support[j]+total[j]+load, 0.)
            print(label, len(contacts), contacts[0], contacts[-1], total[2],
                  max(float(p["contact_penetration"]) for p in points))
            if n == 24:
                verify_preview(root, label)


def test_static_friction(root):
    c = config()
    c["output"]["history_interval"] = 1
    c["geometry"]["initial"] = dict(kind="horizontal-x", tip_offset=[-.003, 0., 0.])
    c["boundary"]["tow_point"]["position"][2] = 0.
    c["environment"]["seabed"] = dict(enabled=True, z=0.)
    c["contact"] = dict(normal=dict(stiffness=1024., damping=0.),
                        friction=dict(enabled=True, static_coefficient=.5, dynamic_coefficient=.25))
    # The slack terminal node carries 0.125 N, giving a 0.0625 N static limit.
    for j, pull in enumerate((.04, .0625, .062500001, .07)):
        label = "stick"+str(j)
        c["loads"] = dict(nodal_forces=[dict(node=12, force=[0., pull, 0.])])
        if j >= 2:
            run(root, label, c, "no sticking equilibrium")
            continue
        reaction = run(root, label, c)
        near(reaction[1], 0.)
        verify_preview(root, label)
        tip = rows(root/label, "nodes_history.csv")[12::13]
        check(len(tip)==401, label)
        for p in tip:
            near(float(p["contact_normal_force"]), .125)
            near(float(p["contact_friction_fy"]), -pull)
            near(float(p["contact_friction_utilization"]), pull/.0625)
            near(float(p["y"]), 0., 1e-10)
            check(p["contact_sticking"] == "1" and p["contact_slipping"] == "0", p)
    # The tangential reaction must balance both the axial tension and the tip pull.
    taut = deepcopy(c)
    taut["geometry"]["initial"]["tip_offset"][0] = .00003
    taut["loads"]["nodal_forces"][0]["force"] = [.1, .03, 0.]
    run(root, "seated", taut)
    pts = rows(root/"seated", "nodes_history.csv")
    edge = rows(root/"seated", "edges_history.csv")[11]
    tx = float(edge["tension"])*(float(pts[12]["x"])-float(pts[11]["x"]))/float(edge["length"])
    near(float(pts[12]["contact_friction_fx"]), tx-.1)
    near(float(pts[12]["contact_friction_fy"]), -.03)
    for p in pts[12::13]:
        check(p["contact_sticking"]=="1", p)
        for k in "xyz":
            near(float(p[k]), float(pts[12][k]), 1e-9)
    verify_preview(root, "seated")
    c["loads"]["nodal_forces"][0].update(force=[0., .04, 0.], time_function=dict(
        kind="ramp", t0=.01, t1=.03, start_scale=1., end_scale=2.))
    run(root, "slide", c)
    tip = rows(root/"slide", "nodes_history.csv")[12::13]
    first_slip = next(p for p in tip if p["contact_slipping"]=="1")
    near(float(first_slip["time"]), .02125, .000251)
    near(float(first_slip["contact_friction_fy"]), -.03125)
    check(float(tip[-1]["vy"])>0., "stuck after overload")
    c["environment"]["seabed"]["grid_path"] = "flat.dat"
    (root/"flat.dat").write_text("-1 -1 5 2 2 2\n0 0 0 0")
    run(root, "grid-friction", c, "requires a flat seabed")


def test_combined_loads(root):
    free = config()
    free.pop("initialization")
    connector = dict(node=12, anchor=[1., 0., -13.], stiffness=100., damping=2.)
    free["loads"] = dict(spring_dampers=[connector])
    for name, length, expected in [("legacy", None, 100.), ("explicit-zero", 0., 100.),
                                   ("rest", 1., 0.), ("compressed", 1.25, -25.)]:
        if length is not None:
            connector["rest_length"] = length
        run(root, name, free)
        initial = rows(root/name, "summary_history.csv")[0]
        near(float(initial["time"]), 0.)
        near(float(initial["external_spring_force_total_x"]), expected)
        near(float(initial["max_external_spring_force"]), abs(expected))
        saved = json.loads((root/name/"case.json").read_bytes())["spring_dampers"][0]
        near(saved.get("rest_length", 0.), length or 0.)
    connector["rest_length"] = -1.
    run(root, "negative-length", free, "rest_length")

    c = config("der-axial-bending")
    c["output"]["history_interval"] = 1
    c["line"]["EI"] = .1
    c["tow_connection"] = dict(kind="applied-bending-moment", applied_moment=[0., .03, 0.])
    spring = dict(node=12, anchor=[0., 0., -13.], stiffness=5., damping=.1)
    c["loads"] = dict(nodal_forces=[dict(node=12, force=[.1, 0., 0.])],
                      distributed_forces=[dict(s0=1., s1=2., force_per_length=[0., 0., -1.])],
                      spring_dampers=[spring])
    r = run(root, "combined", c)
    points, _ = verify_hold(root/"combined", interval=1)
    verify_preview(root, "combined")
    # Rebuild the force and moment balance about the tow from the node coordinates.
    fx = .1 - 5*float(points[-1]["x"])
    fz = 5*(-13.-float(points[-1]["z"]))
    near(r[0]+fx, 0.)
    near(r[2]+fz, 4.)
    moment = .03+(float(points[-1]["z"])+10.)*fx-float(points[-1]["x"])*fz
    for j, p in enumerate(points):
        weight = .125 if j in (0, 12) else .25
        extra = .125 if j in (4, 8) else (.25 if 4 < j < 8 else 0.)
        moment += float(p["x"])*(weight+extra)
    near(moment, 0., 3e-7)
    spring["anchor_velocity"] = [.1, 0., 0.]
    run(root, "moving-spring", c, "stationary spring anchors")
    del spring["anchor_velocity"]
    c["line"]["EI"] = 0.
    run(root, "zero-EI", c, "positive EI")


def test_start_motion(root):
    c = config()
    c["output"]["history_interval"] = 1
    c["boundary"] = dict(kind="prescribed-motion", tow_point=dict(
        position=[0., 0., -10.], motion=dict(kind="sinusoidal", amplitude=[.002, 0., 0.],
                                            frequency_hz=2., phase=math.pi/2)))
    def check_path(label, x):
        reaction = run(root, label, c)
        near(reaction[2], 3.)
        verify_preview(root, label)
        frames = rows(root/label, "nodes_history.csv")
        for p in frames[:13]:
            near(float(p["x"]), x(0.))
        for p in frames[::13]:
            near(float(p["x"]), x(float(p["time"])), 1e-11)
        check(abs(float(frames[-12]["x"])-x(0.))>1e-8, "no response to prescribed motion")
    check_path("sine", lambda t: .002*math.cos(4*math.pi*t))
    # Three knots with successive slopes in the ratio 1:5 give zero
    # initial velocity in the natural cubic spline. Include the mounting arm.
    motion = dict(kind="platform-pose", offset_body=[.2, 0., 0.], samples=[
        dict(time=t, position=[x, 0., -10.], rpy_rad=[0., 0., 0.])
        for t, x in [(0., 0.), (.05, .0002), (.1, .0012)]])
    c["boundary"]["tow_point"] = dict(motion=motion)
    check_path("platform", lambda t: .2+.0002*(t/.05)**3)
    motion["samples"][1]["rpy_rad"][2] = .01
    run(root, "rotating-platform", c, "zero initial fairlead velocity")
    (root/"tow.csv").write_text("time,x,y,z\n0,1,0,-10\n.01,1,0,-10\n.05,1.002,0,-10\n")
    c["boundary"]["tow_point"] = dict(motion=dict(kind="csv", csv="tow.csv"))
    check_path("table", lambda t: 1.+.05*max(t-.01, 0.))


def test_prestress(root):
    c = config()
    c["geometry"] = dict(line_length=3., ds=2.1, initial=dict(
        kind="polyline", positions=[[0., 0., -10.], [1.0002, 0., -10.], [3.0006, 0., -10.]],
        rest_mode="specified", rest_lengths=[1., 2.]))
    c["line"]["wet_weight_per_length"] = 0.
    c["loads"] = dict(nodal_forces=[dict(node=2, force=[2., 0., 0.])])
    reaction = run(root, "prestress", c)
    near(reaction[0], -2.)
    points, edges = verify_hold(root/"prestress")
    near(float(points[-1]["x"]), 3.0006)
    check([float(e["rest_length"]) for e in edges] == [1., 2.], "material intervals changed")
    for e in edges:
        near(float(e["tension"]), 2.)
    stats = json.loads((root/"prestress"/"summary.json").read_bytes())["initialization"]
    check(stats["iterations"] == 0, "disturbed an existing equilibrium")


def test_preview(root):
    for model in MODELS:
        cfg = config(model)
        cfg["geometry"]["initial"]["kind"] = "horizontal-x"
        if model != "quadratic-rod":
            cfg["output"]["history_interval"] = 0
        src = root/"preview.json"
        src.write_text(json.dumps(cfg), encoding="utf-8")
        verify_preview(root, model, src)
        out = root/(model+"-preview")
        src.write_text(json.dumps(cfg), encoding="utf-8")
        args = [SOLVER, "--case-config", src, "--output", out]
        del cfg["initialization"]
        src.write_text(json.dumps(cfg), encoding="utf-8")
        for flag in ("--require-static", "--static-preview"):
            result = subprocess.run([*args, flag], capture_output=True, timeout=30)
            check(result.returncode and b"initialization.mode=static required" in result.stderr, result)


def test_guards(root):
    base = config()
    for i, (key, value, message) in enumerate([
            ("max_iterations", 1, "worst_dof="), ("mode", "unknown", "initialization.mode"),
            ("force_tolerance_N", 0, "positive tolerances"), ("typo", 1, "unsupported initialization")]):
        c = deepcopy(base)
        c["initialization"][key] = value
        run(root, "invalid"+str(i), c, message)
    c = deepcopy(base)
    c["boundary"] = dict(kind="prescribed-motion", tow_point=dict(position=[0., 0., -10.],
                           motion=dict(kind="constant-velocity", velocity=[1., 0., 0.])))
    run(root, "moving", c, "zero initial fairlead velocity")
    c = deepcopy(base)
    del c["initialization"]
    run(root, "default", c)
    c["initialization"] = dict(mode="given")
    run(root, "given", c)
    for file in (root/"default").iterdir():
        check(file.read_bytes() == (root/"given"/file.name).read_bytes(), file.name)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        for test in (test_models, test_preview, test_flow, test_static_still_water, test_boundary,
                     test_grid, test_static_friction, test_combined_loads, test_start_motion,
                     test_prestress, test_guards):
            test(Path(temp))
            print("PASS", test.__name__)
