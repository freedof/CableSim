"""Run the same F02 stroke with two inertia rules and a native Euler control."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

BASE = Path(__file__).with_name("three_node_hold_cycle.json")
GROUPS = (("lumped", "lumped", "imex-axial"), ("consistent", "consistent", "imex-axial"),
          ("native-euler", "lumped", "semi-implicit-euler"))


def run(exe, root):
    for key, mass, integrator in GROUPS:
        cfg = json.loads(BASE.read_text(encoding="utf-8"))
        cfg["environment"]["water"]["current"]["velocity"] = [0.02, 0, 0]
        cfg["model"] = dict(element="centerline-lumped-bilinear", compression_ratio=0.1,
                            integrator=integrator, mass_discretization=mass)
        path = root / key
        path.mkdir(parents=True, exist_ok=True)
        source = path / "input.json"
        source.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        with (path / "run.log").open("w", encoding="utf-8") as log:
            result = subprocess.run([exe, "--case-config", source, "--output", path / "result"],
                                    stdout=log, stderr=subprocess.STDOUT)
        print(key, result.returncode, flush=True)
        result.check_returncode()
        s = json.loads((path / "result/summary.json").read_text())
        if not (s["completed"] and s["final_time"] == 70 and
                abs(s["payout_deployed_length"]-3) < 1e-8 and
                s["payout_node_release_count"] == s["payout_node_retrieval_count"] == 3):
            raise ValueError(f"{key}: incomplete round trip")
        actual = json.loads((path / "result/case.json").read_text())
        assert actual["consistent_mass_enabled"] == (mass=="consistent")
        with (path / "result/edges_history.csv").open() as f:
            samples = [(float(r["time"]), float(r["tension"])) for r in csv.DictReader(f) if r["edge"]=="0"]
        peak_time, peak = max(samples, key=lambda p:p[1])
        targets = {"consistent": (35.4135,30.3975), "lumped": (35.4184,30.4286),
                   "native-euler": (4.00783,32.8818)}
        t, v = targets[key]
        assert abs(peak_time-t)<.02 and abs(peak-v)<.02 and abs(samples[-1][1]-25.1552)<.002
        with (path / "result/nodes_history.csv").open() as f:
            near = [(float(r["time"]),float(r["z"])) for r in csv.DictReader(f) if r["node"]=="1"]
        t, z = min(near,key=lambda item:abs(item[0]-3.05365))
        expected_z = {"consistent":-.0295590, "lumped":-.0282531, "native-euler":-.0282546}
        assert abs(t-3.05365)<1e-5 and abs(z-expected_z[key])<.00005
        with (path / "result/summary_history.csv").open() as f:
            held = [float(r["payout_deployed_length"]) for r in csv.DictReader(f) if 5<=float(r["time"])<=35]
        assert held and max(abs(length-4.125) for length in held)<1e-5


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.output:
        run(args.exe.resolve(), args.output)
    else:
        with TemporaryDirectory() as temp:
            run(args.exe.resolve(), Path(temp))
