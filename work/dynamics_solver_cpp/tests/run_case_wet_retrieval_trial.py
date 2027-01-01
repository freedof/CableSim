"""Strict control and opt-in wet retrieval on the same material cycle."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def check(exe, source):
    case = json.loads(source.read_text())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for group, dt in (("strict", .001), ("tight", .001), ("projected", .001), ("half", .0005)):
            cfg = json.loads(json.dumps(case))
            policy = cfg["topology"]["payout_retrieval"]
            budget = policy["water_retrieval_trial"]
            if group == "strict":
                del policy["water_retrieval_trial"]
                assert cfg == json.loads(source.with_name("full_cycle.json").read_text())
            if group == "tight":
                budget["max_kinetic_energy_change_j"] = 1e-12
            cfg["time"]["dt"] = dt
            path = root / (group + ".json")
            path.write_text(json.dumps(cfg))
            out = root / group
            proc = subprocess.run([exe, "--case-config", str(path), "--output", str(out)],
                                  capture_output=True, text=True)
            s = json.loads((out / "summary.json").read_text())
            if group in ("strict", "tight"):
                reason = "unequal material stretches" if group == "strict" else "kinetic energy budget"
                assert proc.returncode and not s["completed"] and reason in s["run_message"]
                assert abs(s["final_time"] - 7.774) < 1e-6 and s["payout_node_retrieval_count"] == 0
                if group == "tight":
                    for name in ("line.csv", "edges.csv"):
                        assert (out / name).read_bytes() == (root / "strict" / name).read_bytes()
                continue
            assert proc.returncode == 0 and s["completed"], proc.stderr
            assert s["final_time"] == 13 and s["payout_deployed_length"] == 6 and s["payout_speed"] == 0
            assert s["payout_node_retrieval_count"] == s["payout_node_release_count"] == 10
            with (out / "summary_history.csv").open() as f:
                rows = list(csv.DictReader(f))
            pauses = [r for r in rows if 6 < float(r["time"]) < 7]
            assert pauses and all(float(r["payout_deployed_length"]) == 7 and float(r["payout_speed"]) == 0 for r in pauses)
            events = {int(r["payout_node_retrieval_count"]): r for r in rows if r["last_retrieval_merge"] == "water-projected"}
            assert set(events) == set(range(1, 11))
            for r in events.values():
                t = float(r["retrieval_merged_tension"])
                for key in ("retrieval_near_tension", "retrieval_far_tension"):
                    old = float(r[key])
                    assert old > 0 and abs(t-old) / old <= budget["max_relative_tension_change"]
                for kind in ("material", "water"):
                    prefix = "topology_event_" + kind
                    assert abs(float(r[prefix+"_momentum_jump"])) <= 1e-10
                    assert abs(float(r[prefix+"_kinetic_energy_jump"])) <= budget["max_kinetic_energy_change_j"]
            first = events[1]
            assert math.isclose(float(first["topology_event_time"]), 7+math.sqrt(.6), abs_tol=1e-5)
            expected = 2.52475 if group == "projected" else 2.35876
            assert abs(float(first["retrieval_merged_tension"])-expected) < 5e-4

        weighted = source.with_name("full_cycle_projected_wet1.json")
        expected_cfg = json.loads(json.dumps(case))
        expected_cfg["line"]["wet_weight_per_length"] = 1
        assert json.loads(weighted.read_text()) == expected_cfg
        out = root / "weighted"
        proc = subprocess.run([exe, "--case-config", str(weighted), "--output", str(out)],
                              capture_output=True, text=True)
        s = json.loads((out / "summary.json").read_text())
        assert proc.returncode and not s["completed"] and "retrieval requires codirectional collinear" in s["run_message"]
        assert s["payout_node_release_count"] == 10 and s["payout_node_retrieval_count"] == 0
        assert abs(s["final_time"]-7.774)<1e-6 and abs(s["payout_deployed_length"]-6.94009)<1e-5
        with (out / "summary_history.csv").open() as f:
            rows = list(csv.DictReader(f))
        releases = {int(r["payout_node_release_count"]): r for r in rows if int(r["payout_node_release_count"])}
        assert set(releases) == set(range(1,11))
        for r in releases.values():
            for key in ("material_momentum","material_kinetic_energy","water_momentum","water_kinetic_energy"):
                assert abs(float(r["topology_event_"+key+"_jump"])) < 1e-10

        for weight, suffix in ((0, ""), (1, "_wet1")):
            angle_case = source.with_name("full_cycle_direct_2deg" + suffix + ".json")
            control = json.loads(json.dumps(case))
            control["line"]["wet_weight_per_length"] = weight
            policy = control["topology"]["payout_retrieval"]
            del policy["water_retrieval_trial"]
            policy["retrieval_merge_policy"] = "direct-2deg"
            assert json.loads(angle_case.read_text()) == control
            out = root / ("angle" + suffix)
            subprocess.run([exe, "--case-config", str(angle_case), "--output", str(out)], check=True)
            s = json.loads((out / "summary.json").read_text())
            assert s["completed"] and s["final_time"] == 13 and s["payout_deployed_length"] == 6
            assert s["payout_node_release_count"] == s["payout_node_retrieval_count"] == 10
            events = {}
            with (out / "summary_history.csv").open() as f:
                for r in csv.DictReader(f):
                    if r["last_retrieval_merge"] == "direct-2deg":
                        events.setdefault(int(r["payout_node_retrieval_count"]), r)
            assert set(events) == set(range(1, 11))
            if weight:
                first, eighth = events[1], events[8]
                assert abs(float(first["topology_event_time"]) - (7+math.sqrt(.6))) < 1e-5
                for r, reference in ((first, (10.4579, 10.3729, 10.3970)), (eighth, (3.37324, 3.33404, 2.88184))):
                    for key, expected in zip(("retrieval_near_tension", "retrieval_far_tension", "retrieval_merged_tension"), reference):
                        assert abs(float(r[key])-expected) < .002
                assert abs(float(first["topology_event_water_kinetic_energy_jump"])) > 1e-8


if __name__ == "__main__":
    check(sys.argv[1], Path(sys.argv[2]))
