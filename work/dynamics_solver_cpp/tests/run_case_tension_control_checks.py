"""Exercise the sampled controller and signed material transport through run_case."""
import csv
import json
import math
import subprocess
import sys
import tempfile
from copy import deepcopy
from pathlib import Path


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def close(value, expected, tolerance, label):
    check(abs(float(value) - expected) <= tolerance, f"{label}: {value} vs {expected}")


def main(exe, example):
    base = json.loads(Path(example).read_text())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def run(name, cfg, failure=None):
            path = root / (name + ".json")
            out = root / name
            path.write_text(json.dumps(cfg))
            p = subprocess.run([exe, "--case-config", str(path), "--output", str(out)],
                               capture_output=True, text=True)
            log = p.stdout + p.stderr
            if failure:
                check(p.returncode != 0 and failure in log, name + ": " + log)
                return
            check(p.returncode == 0, name + ": " + log)
            with (out / "summary_history.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            return json.loads((out / "summary.json").read_text()), rows

        def payout(cfg):
            return cfg["topology"]["payout_retrieval"]

        # Independent equilibrium: anchor_x = L*(1+T/EA) + T/k.
        s, rows = run("closed", base)
        close(s["fairlead_tension"], 2, 0.02, "final fairlead tension")
        close(s["payout_deployed_length"], (1.36 - 2 / 40) / (1 + 2 / 200), 0.001, "static length")
        check(s["tension_control_updates"] == 400 and s["payout_node_retrieval_count"] == 1,
              "control must sample at 20 Hz, including across a merge")
        check(float(rows[1]["payout_speed"]) < 0 and max(float(r["payout_speed"]) for r in rows) > 0,
              "initial retrieval followed by payout after tension overshoot")
        check(max(abs(float(r["payout_speed"])) for r in rows) <= 0.080001, "speed limit")
        check(max(abs(float(r["topology_event_material_momentum_jump"])) for r in rows) < 1e-10,
              "merge changed total material momentum")

        # A tick is sampled from the accepted state at its START. The command
        # stays fixed as the mechanical solver advances; it is not re-sampled at every substep.
        cfg = deepcopy(base)
        cfg["time"].update(t_end=0.54, dt=0.007)
        cfg["output"]["history_interval"] = 1
        s, rows = run("accepted", cfg)
        for prev, r in zip(rows, rows[1:]):
            n = int(r["tension_control_updates"])
            if n != int(prev["tension_control_updates"]):
                close(r["control_sample_time"], float(prev["time"]), 1e-10, "sample state time")
                close(r["control_sample_time"], (n-1)*0.05, 1e-10, "tick clock")
                close(r["control_sample_tension"], float(prev["fairlead_tension"]), 1e-8, "accepted feedback")
                check(abs(float(r["control_speed_command"])-float(prev["control_speed_command"])) <= 0.010001,
                      "command slew")
            else:
                check(r["control_speed_command"] == prev["control_speed_command"], "resampled between ticks")
        check(s["tension_control_updates"] == 11 and s["step_count"] > 11, "step-independent sampling")

        cfg = deepcopy(base)
        cfg["time"]["t_end"] = 1
        cfg["geometry"]["initial"]["tip_offset"] = [1.36 * 2 / 200, 0, 0]
        cfg["loads"]["spring_dampers"][0]["anchor"][0] = 1.36 * (1 + 2 / 200) + 2 / 40
        s, rows = run("initially_balanced", cfg)
        for r in rows:
            close(r["fairlead_tension"], 2, 1e-6, "balanced cable tension")
            close(r["payout_speed"], 0, 1e-10, "spontaneous actuation at target")
        check(s["topology_event_count"] == 0, "spurious event at target")

        # Unreachable targets must stop safely, not force the tension or wind up.
        for bound in ("min_length", "max_length"):
            cfg = deepcopy(base)
            c = payout(cfg)["tension_control"]
            if bound == "min_length":
                c.update(target=20, min_length=1.345)
            else:
                cfg["geometry"]["initial"]["tip_offset"] = [0.10, 0, 0]
                cfg["loads"]["spring_dampers"][0]["anchor"][0] = 1.65
                c.update(target=0.1, max_length=1.38)
            cfg["time"]["t_end"] = 3
            s, rows = run(bound, cfg)
            lengths = [float(r["payout_deployed_length"]) for r in rows]
            check(min(lengths) >= c["min_length"]-1e-6 and max(lengths) <= c["max_length"]+1e-6,
                  bound + " crossed")
            close(s["payout_deployed_length"], c[bound], 1e-6, bound)
            close(s["payout_speed"], 0, 1e-8, bound + " final speed")
            close(float(rows[-1]["control_integral"]), float(rows[-5]["control_integral"]), 1e-9, "anti-windup")
            check(s["control_limited"], "unreachable target not marked as limited")

        # Signed ramps have an independent analytical length integral, including
        # during direction reversal and on a finite stationary plateau.
        for name, u0, u1, t0, t1, end in (("reverse", 1, -1, 1, 3, 4),
                                         ("stop", -1, 0, 0.5, 1.5, 2.5)):
            cfg = deepcopy(base)
            p = payout(cfg)
            del p["tension_control"]
            p.update(speed=0.30, material_transport_enabled=True, bidirectional_transport_enabled=True,
                     speed_time_function=dict(kind="ramp", t0=t0, t1=t1, start_scale=u0, end_scale=u1))
            cfg["time"]["t_end"] = end
            cfg.pop("loads")
            s, rows = run(name, cfg)
            for r in rows:
                t = float(r["time"])
                d = min(max(t-t0, 0), t1-t0)
                expected = 1.36 + 0.30*(u0*min(t, t0) + u0*d + (u1-u0)*d*d/(2*(t1-t0))
                                        + u1*max(t-t1, 0))
                close(r["payout_deployed_length"], expected, 8e-6, name + " integrated length")
                check(math.isfinite(float(r["material_energy_balance_error"])), "nonfinite energy audit")
                close(r["topology_event_material_momentum_jump"], 0, 1e-9, "event momentum")
            check(s["tension_control_updates"] == 0 and s["payout_node_retrieval_count"] >= 1, name)
            if name == "reverse":
                check(s["payout_node_release_count"] == s["payout_node_retrieval_count"], "round trip node count")
            else:
                close(s["payout_speed"], 0, 1e-12, "stopped")
                plateau = [r for r in rows if float(r["time"]) > t1+0.01]
                check(len({r["topology_event_count"] for r in plateau}) == 1, "events while stopped")

        cfg = deepcopy(base)
        p = payout(cfg)
        del p["tension_control"]
        p.update(speed=-0.12, material_transport_enabled=True, bidirectional_transport_enabled=True,
                 initial_first_edge_length=0.10)
        cfg["time"]["t_end"] = 0.02
        s, _ = run("start_at_merge", cfg)
        close(s["payout_deployed_length"], 1.35-0.12*0.02, 1e-6, "no lost first increment at merge")
        close(s["topology_event_time"], 0.0, 1e-14, "initial threshold merge time")
        check(s["payout_node_retrieval_count"] == 1, "missing initial merge")

        cfg = deepcopy(base)
        payout(cfg)["speed"] = 0.1
        run("conflicting_drive", cfg, "no prescribed speed")
        cfg = deepcopy(base)
        payout(cfg)["tension_control"]["min_length"] = 1.4
        run("out_of_range", cfg, "initial wet length")


if __name__ == "__main__":
    main(*sys.argv[1:])
