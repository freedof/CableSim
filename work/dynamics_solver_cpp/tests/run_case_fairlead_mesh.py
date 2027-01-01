"""Exercise the graded mesh via the public JSON / IMEX route."""
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path


def main(exe, source):
    template = json.loads(Path(source).read_text())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def run(name, cfg, error=None):
            path = root / (name + ".json")
            path.write_text(json.dumps(cfg))
            out = root / name
            r = subprocess.run([exe, "--case-config", str(path), "--output", str(out)],
                               capture_output=True, text=True)
            if error:
                assert r.returncode and error in r.stderr, r.stderr
                return
            assert r.returncode == 0, r.stderr
            return out

        for direction in ("payout", "retrieval"):
            cfg = json.loads(json.dumps(template))
            p = cfg["topology"]["payout_retrieval"]
            if direction == "retrieval":
                # The wet merge guard still rejects non-affine inlet velocity.
                # Test the dynamic dry route here; conservative wet retrieval
                # with known representable velocity is covered in C++.
                p.update(speed=-p["speed"], water_collinear_events_enabled=False)
                cfg["line"]["added_mass_enabled"] = False
                cfg["boundary"]["tow_point"]["motion"]["velocity"][0] = -p["speed"]
            out = run(direction, cfg)
            s = json.loads((out / "summary.json").read_text())
            assert math.isclose(s["payout_deployed_length"], 6 + 5*p["speed"], abs_tol=1e-8)
            counter = "fairlead_window_merges" if direction == "payout" else "fairlead_window_splits"
            assert s[counter] > 0 and s["topology_event_count"] >= 9, s
            print(f"{direction}: deployed={s['payout_deployed_length']} m, "
                  f"inlet events={s['topology_event_count']}, {counter}={s[counter]}")
            with (out / "nodes_history.csv").open() as f:
                initial = [float(row["s"]) for row in csv.DictReader(f) if row["step"] == "0"]
            assert initial[1] == .1 and initial[-1] == 6 and initial[-5:] == [4, 4.5, 5, 5.5, 6]
            with (out / "summary_history.csv").open() as f:
                rows = list(csv.DictReader(f))
            for row in rows:
                assert abs(float(row["topology_event_material_momentum_jump"])) < 1e-10
                if direction == "payout":
                    for field in ("water_momentum", "water_kinetic_energy"):
                        assert abs(float(row["topology_event_"+field+"_jump"])) < 1e-10

        p = template["topology"]["payout_retrieval"]
        p["fairlead_mesh"]["near_ds"] = .6
        run("invalid", template, "fairlead_mesh")
        template["time"]["t_end"] = .02
        p["fairlead_mesh"] = {"enabled": False}
        disabled = run("disabled", template)
        del p["fairlead_mesh"]
        legacy = run("legacy", template)
        for file in ("nodes_history.csv", "summary_history.csv", "summary.json"):
            assert (disabled / file).read_bytes() == (legacy / file).read_bytes(), file


if __name__ == "__main__":
    main(*sys.argv[1:])
