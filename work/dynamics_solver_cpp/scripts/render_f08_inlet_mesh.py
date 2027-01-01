"""Build the offline F08-5 mesh comparison from the verification probe's CSVs."""
import argparse
import csv
import json
from pathlib import Path


def load(folder, name):
    with (folder / name).open(encoding="utf-8", newline="") as stream:
        return [{k: v if k == "frame" else float(v) for k, v in row.items()}
                for row in csv.DictReader(stream)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    root = parser.parse_args().folder
    rows, shapes, series = [load(root, n + ".csv") for n in ("summary", "shapes", "traces")]
    payload = {}
    for h in (0.5, 0.25, 0.125):
        summary = [r for r in rows if r["h"] == h]
        if {(r["dt_us"], r["id"]) for r in summary} != {(d, i) for d in (2, 4) for i in (5, 6)}:
            raise ValueError(f"incomplete summary: h={h}")
        lines = {}
        for i in (5, 6):
            lines[i] = [[r[k] for k in ("t_ms", "merged_fx", "held_fx", "delta_N")]
                        for r in series if r["h"] == h and r["id"] == i]
            if not lines[i] or lines[i][0][0] >= 0 or lines[i][-1][0] != 100:
                raise ValueError(f"incomplete event trace: h={h}, ID={i}")
        frames = {}
        for r in shapes:
            if r["h"] == h:
                frames.setdefault(r["frame"], []).append([r[k] for k in ("id", "s", "x", "z")])
        if set(frames) != {"initial", "before", "after", "held_end", "merged_end"}:
            raise ValueError(f"incomplete shapes: h={h}")
        payload[str(h)] = dict(summary=summary, lines=lines, frames=frames)
    template = Path(__file__).with_name("f08_inlet_mesh_report.html")
    html = template.read_text(encoding="utf-8").replace("__RESULTS__", json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    (root / "report.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    main()
