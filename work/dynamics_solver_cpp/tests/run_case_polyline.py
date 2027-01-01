"""F23-2c: verify the actual solver mesh, not only the input preview."""
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def run(folder, config, error=None):
    path = folder / "input.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    task = subprocess.run([sys.argv[1], "--case-config", str(path), "--output", str(folder)],
                          capture_output=True, text=True)
    if error:
        assert task.returncode and error in task.stderr + task.stdout, (error, task.stderr, task.stdout)
        return
    assert not task.returncode, task.stderr

    def history(name):
        with (folder / (name + "_history.csv")).open() as f:
            return list(csv.DictReader(f))
    return history("nodes"), history("edges")


def close(a, b):
    assert math.isclose(float(a), b, rel_tol=1e-11, abs_tol=1e-12), (a, b)


def verify(folder):
    points = [[2, 3, -1], [2.6, 3.8, -1], [2.6, 3.8, -1.5]]
    initial = dict(kind="polyline", positions=points, rest_mode="unstrained")
    geometry = dict(line_length=1.5, ds=1, initial=initial)
    base = dict(version=1, geometry=geometry, time=dict(dt=.001, t_end=.002, history_interval=1),
                boundary=dict(kind="fixed", tow_point=dict(position=points[0])),
                line=dict(mass_per_length=1, EA=1000, EI=0))
    for element in ("centerline-lumped", "der-axial", "der-axial-bending"):
        base["model"] = dict(element=element, integrator="imex-axial", compression="tension-only")
        base["line"]["EI"] = .01 if element == "der-axial-bending" else 0
        for mode, length, rest, tension in (("unstrained", 1.5, [1, .5], [0, 0]),
                                            ("specified", 1.6, [.8, .8], [250, 0])):
            initial["rest_mode"] = mode
            geometry["line_length"] = length
            nodes, edges = run(folder, base)
            assert len(nodes) == 9 and len(edges) == 6
            for i, node in enumerate(nodes[:3]):
                close(node["s"], sum(rest[:i]))
                for key, coordinate in zip("xyz", points[i]):
                    close(node[key], coordinate)
            for i, edge in enumerate(edges[:2]):
                close(edge["rest_length"], rest[i])
                close(edge["length"], [1, .5][i])
                close(edge["strain"], [1, .5][i] / rest[i] - 1)
                close(edge["tension"], tension[i])
            if base["line"]["EI"]:
                assert float(nodes[1]["bending_force"]) > 0
            for node in nodes[::3]:
                for key, coordinate in zip("xyz", points[0]):
                    close(node[key], coordinate)

        explicit = dict(initial, rest_lengths=[.96, .64])
        nodes, edges = run(folder, dict(base, geometry=dict(geometry, initial=explicit)))
        close(nodes[1]["s"], .96)
        close(edges[0]["rest_length"], .96)
        close(edges[1]["rest_length"], .64)
        close(edges[0]["tension"], base["line"]["EA"] * (1 / .96 - 1))

    for fields, error in [
        (dict(rest_lengths=[.96]), "rest_lengths"), (dict(rest_lengths=[]), "rest_lengths"),
        (dict(rest_lengths=[.9, .6]), "line_length"), (dict(rest_lengths=[0, 1.6]), "material interval"),
        (dict(rest_lengths=[1, .5], rest_mode="unstrained"), "rest_lengths"),
        (dict(positions=[]), "positions"), (dict(positions=[points[0]] * 2), "chord"),
        (dict(positions=points[::-1]), "tow point"), (dict(positions=[points[0], [4, 3, -1]]), "ds"),
        (dict(rest_mode="unstrained"), "line_length"), (dict(rest_mode="unknown"), "rest_mode"),
        (dict(tip_offset=[0, 0, 0]), "tip_offset"), (dict(kind="horizontal-x"), "polyline"),
    ]:
        run(folder, dict(base, geometry=dict(geometry, initial=dict(initial, **fields))), error)
    run(folder, dict(base, topology=dict(kind="payout-retrieval")), "fixed length")

    # Same horizontal grid and loading; only the input representation differs.
    base["geometry"] = dict(line_length=2, ds=.5, initial=dict(kind="horizontal-x"))
    base["line"]["wet_weight_per_length"] = 1
    preset = run(folder, base)
    base["geometry"]["initial"] = dict(kind="polyline", rest_mode="unstrained",
                                       positions=[[2 + i*.5, 3, -1] for i in range(5)])
    imported = run(folder, base)
    for original, actual in zip(preset, imported):
        assert len(original) == len(actual)
        for a, b in zip(original, actual):
            for key in a:
                # The legacy history is printed to six significant figures.
                assert math.isclose(float(a[key]), float(b[key]), rel_tol=5e-6, abs_tol=1e-12), (a, b)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))
