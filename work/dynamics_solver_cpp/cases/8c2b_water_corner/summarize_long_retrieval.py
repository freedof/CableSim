"""Summarize the four equal-distance windows of the --adaptive-long audit."""
import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean


def summarize(directory):
    series = defaultdict(list)
    with (directory / "frames.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["direction"], row["policy"], float(row["mesh"]), float(row["timestep"])
            series[key].append(row)
    expected = {(direction, policy, h, dt) for direction in ("normal", "chord")
                for policy, h, dt in (("adaptive", .5, .00125), ("adaptive", .25, .00125),
                                      ("reference", .03125, .00125), ("reference", .0625, .00125),
                                      ("reference", .03125, .000625))}
    if set(series) != expected:
        raise ValueError("missing or unexpected long-stroke series")
    records = []
    for (direction, policy, h, dt), rows in series.items():
        if len(rows) != 241 or any(abs(float(r["retrieved"]) - i * .01) > 1e-9
                                   for i, r in enumerate(rows)):
            raise ValueError("expected aligned samples over 2.40 m")
        for i in range(4):
            # Disjoint intervals (a,b]; the first interval also owns t=0 and its event.
            indices = slice(60*i + int(i != 0), 60*(i+1)+1)
            window = rows[indices]
            last = window[-1]
            record = dict(direction=direction, policy=policy, mesh=h, timestep=dt,
                          start_m=round(i*.60, 2), end_m=round((i+1)*.60, 2), samples=len(window),
                          events_end=int(last["events"]),
                          events_in_window=int(last["events"])-(int(rows[60*i]["events"]) if i else 0),
                          min_second=min(float(r["second"]) for r in window),
                          max_second=max(float(r["second"]) for r in window))
            for metric in ("dT", "dP", "dK"):
                errors = [float(r[metric]) for r in window]
                record["rms_"+metric] = math.sqrt(mean(e*e for e in errors))
                record["mean_"+metric] = mean(errors)
                record["peak_abs_"+metric] = max(map(abs, errors))
                record["end_"+metric] = errors[-1]
            for field in ("sum_jump_T", "sum_jump_P_norm", "sum_jump_K",
                          "sum_abs_T", "sum_abs_P", "sum_abs_K"):
                record[field] = float(last[field])
            def p(r, prefix=""):
                return tuple(float(r[prefix+key]) for key in ("Px", "Py", "Pz"))
            p_scale = math.sqrt(mean(sum(x*x for x in p(r, "ref_")) for r in window))
            record["relative_rms_dP"] = record["rms_dP"] / p_scale
            half_dt = series[direction, "reference", .03125, .000625][indices]
            record["half_ref_rms_dP"] = math.sqrt(mean(math.dist(p(r), p(b))**2
                                                       for r, b in zip(window, half_dt)))
            for field in ("T", "K"):
                record["half_ref_rms_d"+field] = math.sqrt(mean((float(r[field])-float(b[field]))**2
                                                                for r, b in zip(window, half_dt)))
            records.append(record)
    with (directory / "windows.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    summarize(parser.parse_args().directory)
