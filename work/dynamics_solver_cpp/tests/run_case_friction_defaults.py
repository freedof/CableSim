"""T12: run the same grounded lateral pull through JSON and CLI friction settings."""
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path


def check(exe, template, root):
    base = json.loads(template.read_text(encoding="utf-8"))
    base["geometry"]["initial"] = {"kind": "horizontal-x"}
    base["environment"]["seabed"]["z"] = 0
    base["time"].update(t_end=1, history_interval=25)
    base["loads"] = {"nodal_forces": [{"node": 20, "force": [0, 1, 0]}]}
    base["contact"].pop("friction")
    paths = ("nodes_history.csv", "edges_history.csv", "summary_history.csv")

    def run(name, friction=None, args=()):
        cfg = {**base, "contact": dict(base["contact"])}
        if friction is not None:
            cfg["contact"]["friction"] = friction
        inp, dest = root / (name + ".json"), root / name
        inp.write_text(json.dumps(cfg), encoding="utf-8")
        subprocess.run([exe, "--case-config", inp, *args, "--output", dest], check=True,
                       stdout=subprocess.DEVNULL)
        assert json.loads((dest / "summary.json").read_bytes())["completed"], name
        return (json.loads((dest / "case.json").read_bytes()),
                tuple((dest / p).read_bytes() for p in paths))

    on = {"enabled": True}
    switch = "--seabed-friction"
    legacy = "--seabed-friction-coefficient"
    default = run("json_default", on)
    assert default == run("cli_default", args=[switch]), "enable-only JSON/CLI mismatch"
    assert default == run("legacy_default", {**on, "legacy_coefficient": 0.3})
    assert default[1] == run("explicit_default", {**on, "static_coefficient": .3, "dynamic_coefficient": .3})[1]
    explicit = run("json_explicit", {**on, "static_coefficient": .5, "dynamic_coefficient": .3})
    assert explicit == run("cli_explicit", args=["--seabed-static-friction-coefficient", ".5",
        "--seabed-dynamic-friction-coefficient", ".3", switch])
    single = run("json_single", {**on, "static_coefficient": .5})
    assert single == run("cli_single", args=[switch, "--seabed-static-friction-coefficient", ".5"])
    assert single[1] == run("legacy_half", {**on, "legacy_coefficient": .5})[1]
    assert run("cli_override", {**on, "legacy_coefficient": .5}, [legacy, ".3"]) == default

    off = run("off")
    zero = run("zero", {**on, "legacy_coefficient": 0})
    assert zero == run("cli_zero", args=[legacy, "0", switch])
    assert zero[1] == off[1] == run("explicit_zero", {**on, "static_coefficient": 0, "dynamic_coefficient": 0})[1]
    assert off[0]["seabed_friction_enabled"] is False
    for name in ("off", "json_default", "cli_default"):
        with (root/name/"line.csv").open(newline="") as f:
            nodes = list(csv.DictReader(f))
        force = max(float(n["contact_friction_force"]) for n in nodes)
        tip_y = float(nodes[-1]["y"])
        if name == "off":
            assert force == 0 and tip_y > 0
            free_y = tip_y
        else:
            assert force > 0 and 0 < tip_y < free_y
        assert math.isfinite(tip_y)
        print(f"{name}: final max friction {force:.8g} N, tip lateral displacement {tip_y:.8g} m")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(sys.argv[1], Path(sys.argv[2]), Path(tmp))
