"""Characterize three production IMEX retrievals. No graphical dependencies."""
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def near(a, b, tol, msg):
    check(abs(a-b) <= tol, f"{msg}: {a} vs {b} (tol {tol})")


def audit(out, dt):
    with (out / "summary_history.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    with (out / "edges_history.csv").open() as stream:
        edges = {int(e["step"]): e for e in csv.DictReader(stream) if e["edge"] == "0"}
    final = rows[-1]
    near(float(final["time"]), 27, 1e-9, "completed")
    near(float(final["payout_deployed_length"]), 1.70, 1e-9, "final commanded wet length")
    check(int(final["topology_event_count"]) == int(final["payout_node_retrieval_count"]) == 3
          and int(final["payout_node_release_count"]) == 0, "expected exactly three merges")
    result = []
    cumulative_energy = 0.
    for i, t in enumerate((6., 16., 26.)):
        window = [r for r in rows if int(r["topology_event_count"]) == i+1 and
                  float(r["time"]) <= float(r["topology_event_time"])+.100001]
        check(len(window) > 2 and int(window[0]["payout_node_retrieval_count"]) == i+1,
              "missing merge")
        f = window[0]
        def val(key):
            return float(f[key])
        near(val("time"), t, 1e-8, "event-aligned sample")
        near(val("topology_event_time"), t, 1e-8, "threshold time")
        near(val("payout_deployed_length"), 2.75-.5*i, 1e-9, "commanded material length")
        near(float(window[-1]["time"]), t+.1, dt, "complete 100 ms window")
        for a,b in zip(window, window[1:]):
            check(int(b["step"])-int(a["step"]) == 1, "skipped accepted step in event window")
        e = edges[int(f["step"])]
        chord, rest = float(e["length"]), float(e["rest_length"])
        near(rest, .75, 1e-10, "merged material length")
        left, right, merged = map(val, ("retrieval_near_tension","retrieval_far_tension","retrieval_merged_tension"))
        check(left > 0 and right > 0, "pre-merge lengths cannot be inferred for slack parents")
        near(merged, max(0, 10000*(chord/rest-1)), 2e-8, "chord strain vs assembled tension")
        near(merged, val("fairlead_tension"), 1e-9, "event diagnostic vs accepted state")
        old_length = .25*(1+left/10000) + .50*(1+right/10000)
        check(old_length >= chord-1e-11, "chord longer than taut two-edge path")
        near(val("topology_event_material_momentum_jump"), 0, 1e-10, "instantaneous material momentum")
        near(val("topology_event_inertial_mass_jump"), 0, 1e-11, "instantaneous mass")
        dK, dU, dV = map(val, ("topology_event_material_kinetic_energy_jump",
                               "topology_event_elastic_energy_jump","topology_event_wet_weight_potential_jump"))
        near(dU, (.75*merged**2-.25*left**2-.50*right**2)/20000, 1e-10, "elastic energy change")
        dE = dK+dU+dV
        cumulative_energy += dE
        check(abs(dE) < (.008, .0007, .00004)[i] and abs(cumulative_energy)<.0085, "event energy budget")
        for r in window:
            check(math.isfinite(float(r["fairlead_tension"])) and float(r["fairlead_tension"]) >= 0, "invalid tension")
        low = min(window, key=lambda r: float(r["fairlead_tension"]))
        high = max(window, key=lambda r: float(r["fairlead_tension"]))
        peak = float(high["fairlead_tension"])
        # These ceilings flag regressions, not a requirement to reproduce a numerical spike.
        check(peak < (5.7,3.3,1.8)[i], "excessive post-merge peak")
        result.append(dict(time=t, near_N=left, far_N=right, merged_N=merged,
                           chord_deficit_mm=1000*(old_length-chord), min_N=float(low["fairlead_tension"]),
                           max_N=peak, peak_delay_ms=(float(high["time"])-t)*1000,
                           momentum_jump=val("topology_event_material_momentum_jump"),
                           kinetic_jump_J=dK, elastic_jump_J=dU, potential_jump_J=dV,
                           event_energy_J=dE, cumulative_event_energy_J=cumulative_energy))
    return result


def adaptive_audit(out, dt):
    with (out / "summary_history.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    near(float(rows[-1]["time"]), 27, 1e-9, "completed")
    near(float(rows[-1]["payout_deployed_length"]), 1.70, 1e-9, "commanded wet length")
    check(int(rows[-1]["topology_event_count"]) == int(rows[-1]["payout_node_retrieval_count"]) == 3,
          "extra or missing event")
    check(json.loads((out/"case.json").read_text())["retrieval_merge_policy"] == "adaptive-arc", "policy echo")
    result = []
    next_event = 6.
    for i, policy in enumerate(("local-arc","local-arc","direct-no-risk"),1):
        window = [r for r in rows if int(r["topology_event_count"]) == i and
                  float(r["time"])-float(r["topology_event_time"]) <= .100001]
        check(len(window)>2, "missing adaptive event window")
        r = window[0]
        t = float(r["topology_event_time"])
        near(t, next_event, 2e-8, "threshold from previous cut and reel speed")
        check(r["last_retrieval_merge"]==policy, "wrong adaptive decision")
        check((float(r["last_retrieval_direct_extension"])<0)==(policy=="local-arc"),
              "branch inconsistent with signed extension of the trial chord")
        near(float(r["time"]), t, 1e-8, "event-aligned state")
        near(float(r["payout_deployed_length"]), 3.-.05*(t-1), 1e-9, "commanded length at event")
        near(float(window[-1]["time"])-t,.1,dt,"missing end of observation window")
        for a,b in zip(window,window[1:]):
            check(int(b["step"])==1+int(a["step"]),"skipped accepted step")
        tension = [float(w["fairlead_tension"]) for w in window]
        check(all(math.isfinite(v) and v>0 for v in tension),"false slack or nonfinite tension")
        peak = max(tension)
        near(peak,(1.29,1.90,1.78)[i-1],.05,"100 ms fairlead peak")
        near(tension[0],(1.211,1.834,1.341)[i-1],.015,"post-merge tension")
        for key in ("topology_event_material_momentum_jump","topology_event_inertial_mass_jump"):
            near(float(r[key]),0,1e-11,key)
        energy=sum(float(r[k]) for k in ("topology_event_material_kinetic_energy_jump",
                   "topology_event_elastic_energy_jump","topology_event_wet_weight_potential_jump"))
        check(abs(energy)<(.004,.00085,.00006)[i-1],"event energy budget")
        next_event = t+(float(r["payout_first_edge_rest_length"])-.25)/.05
        result.append(dict(time=t,near_N=float(r["retrieval_near_tension"]),far_N=float(r["retrieval_far_tension"]),
                           merged_N=tension[0],max_N=peak))
    return result


def main(exe, config, mode="direct"):
    with tempfile.TemporaryDirectory() as tmp:
        runs = []
        for name, dt, safety in (("base",.00125,.175), ("fine",.000625,.0875)):
            out = Path(tmp) / name
            subprocess.run([exe,"--case-config",config,"--dt",str(dt),"--payout-event-step-safety",
                            str(safety),"--output",str(out)],check=True)
            runs.append((adaptive_audit if mode=="adaptive" else audit)(out, dt))
        for a,b in zip(*runs):
            for key in ("near_N","far_N","merged_N"):
                near(a[key], b[key], .003, "dt sensitivity: "+key)
            near(a["max_N"], b["max_N"], .05*max(a["max_N"],1), "dt sensitivity: peak")
        print(json.dumps(dict(base=runs[0],fine=runs[1]), indent=2, allow_nan=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
