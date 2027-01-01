"""Speed table through the public JSON interface: guard, knot/zero alignment, invalid inputs."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def main(exe, source):
    cfg = json.loads(Path(source).read_text())
    payout = cfg["topology"]["payout_retrieval"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def run(message=None):
            path = root / "input.json"
            path.write_text(json.dumps(cfg))
            p = subprocess.run([exe, "--case-config", str(path), "--output", str(root)],
                               text=True, capture_output=True)
            if message is None:
                assert p.returncode == 0, p.stderr
            else:
                assert p.returncode != 0 and message in p.stderr, (p.returncode, p.stderr)

        run("unequal material stretches")
        s = json.loads((root / "summary.json").read_text())
        assert s["payout_node_release_count"] == 1 and s["payout_node_retrieval_count"] == 0
        assert json.loads((root / "case.json").read_text())["payout_speed_time_function"] == payout["speed_time_function"]
        with (root / "summary_history.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        assert 2.8997 <= float(rows[-1]["time"]) < 2.9
        assert any(1.81 < float(r["time"]) < 2.29 and float(r["payout_speed"]) == 0
                   and float(r["payout_deployed_length"]) == 1.35 for r in rows)

        cfg["time"].update(dt=.037, t_end=.20)
        cfg["output"]["history_interval"] = 1
        payout["speed"] = .01
        f = payout["speed_time_function"]
        f["points"] = [[.02, 1], [.10, -1], [.15, -1]]
        run()
        with (root / "summary_history.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        for t in [.02, .06, .10, .15, .20]:
            assert any(math.isclose(float(r["time"]), t, abs_tol=1e-12) for r in rows), t
        assert math.isclose(float(rows[-1]["payout_deployed_length"]), .9992, abs_tol=1e-8)
        payout["bidirectional_transport_enabled"] = False
        run("signed speed")
        for points, msg in [([], "at least two"), ([[0, 1], [0, 0]], "strictly increasing"),
                            ([[0, 1], [1]], "[time,scale]")]:
            f["points"] = points
            run(msg)


if __name__ == "__main__":
    main(*sys.argv[1:])
