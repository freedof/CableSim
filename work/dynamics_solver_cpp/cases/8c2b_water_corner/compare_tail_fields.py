"""Audit the chord-direction tail of --tail-fields. Requires NumPy and matplotlib."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

import numpy as np


COARSE, FINE, HALF = (.5, .00125), (.03125, .00125), (.03125, .000625)
# Keep the material that survives the entire window distinct from material that exits.
BORDERS = np.r_[np.arange(0., 4.01, .5), 4.35, 4.5, 4.65]


def save(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load(directory):
    by_time = defaultdict(lambda: defaultdict(list))
    with (directory / "material_nodes.csv").open() as f:
        for r in csv.DictReader(f):
            by_time[round(float(r["time"]), 6)][float(r["mesh"]), float(r["dt"])].append(
                [float(r[k]) for k in ("from_tip", "x", "y", "z", "vx", "vy", "vz", "normal_added_mass_per_m")])
    totals = {}
    with (directory / "frames.csv").open() as f:
        for r in csv.DictReader(f):
            totals[round(float(r["time"]), 6), (float(r["mesh"]), float(r["timestep"]))] = np.array(
                [float(r[k]) for k in ("Px", "Py", "Pz")])
    if sorted(by_time) != [round(42+i*.2, 6) for i in range(31)]:
        raise ValueError("incomplete 42-48 s material history")
    return by_time, totals


def fields(nodes, q):
    e = np.clip(np.searchsorted(nodes[:, 0], q, side="right")-1, 0, len(nodes)-2)
    left, right = nodes[e], nodes[e+1]
    x = (q-left[:, 0])/(right[:, 0]-left[:, 0])
    state = left[:, 1:7] + x[:, None]*(right[:, 1:7]-left[:, 1:7])
    tangent = right[:, 1:4]-left[:, 1:4]
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    return state[:, :3], state[:, 3:], tangent


def proj(t, v):
    return v - t*np.sum(v*t, axis=1)[:, None]


def analyze(directory):
    raw, totals = load(directory)
    bands, balances, profiles = [], [], []
    for time, group in sorted(raw.items()):
        nodes = {k: np.array(v[::-1]) for k, v in group.items()}
        wet = 6.75-.05*time
        mu = nodes[FINE][0, 7]
        for k in (COARSE, FINE, HALF):
            a = nodes[k]
            if (abs(a[0, 0])+abs(a[-1, 0]-wet) > 2e-9 or not np.all(np.diff(a[:, 0]) > 0)
                    or not np.allclose(a[:, 7], mu, rtol=0, atol=1e-12)):
                raise ValueError("misaligned wet material or nonuniform water coefficient")
            a[0, 0], a[-1, 0] = 0., wet
        # Split at every material knot so position/velocity are affine and tangents
        # constant on each open interval. Two-point Gauss integrates squared errors exactly.
        cuts = np.unique(np.clip(np.concatenate([BORDERS, *[a[:, 0] for a in nodes.values()]]), 0., wet))
        lo, hi = cuts[:-1], cuts[1:]
        mid, half = (lo+hi)/2, (hi-lo)/2
        q, w = np.r_[mid-half/np.sqrt(3.), mid+half/np.sqrt(3.)], np.tile(half, 2)
        X, V, T = {}, {}, {}
        for k, a in nodes.items():
            X[k], V[k], T[k] = fields(a, q)
        perpendicular = {k: proj(T[k], V[k]) for k in nodes}
        delta = perpendicular[COARSE]-perpendicular[FINE]
        dv, vavg = V[COARSE]-V[FINE], (V[COARSE]+V[FINE])/2
        vel = (proj(T[COARSE], dv)+proj(T[FINE], dv))/2
        geom = proj(T[COARSE], vavg)-proj(T[FINE], vavg)
        np.testing.assert_allclose(vel+geom, delta, atol=1e-14)
        expected = totals[time, COARSE]-totals[time, FINE]
        direction = expected/np.linalg.norm(expected)
        for k in nodes:
            np.testing.assert_allclose(mu*w@perpendicular[k], totals[time, k], atol=2e-11, rtol=0)
        band_sum = np.zeros(3)
        for l, r in zip(BORDERS[:-1], BORDERS[1:]):
            use = (q >= l) & (q < r)
            L = w[use].sum()
            if L < 1e-10:
                continue
            def rms(a):
                return np.sqrt((w[use] @ (a[use]**2).sum(axis=1))/L)
            def integral(a):
                return mu*w[use]@a[use]
            p = integral(delta)
            band_sum += p
            bands.append(dict(time=time, q0=l, q1=r, wet_length=L,
                              shape_rms=rms(X[COARSE]-X[FINE]), vperp_rms=rms(delta),
                              shape_ref_spread=rms(X[HALF]-X[FINE]),
                              vperp_ref_spread=rms(perpendicular[HALF]-perpendicular[FINE]),
                              angle_rms_deg=rms(np.degrees(np.arccos(np.clip(
                                  (T[COARSE]*T[FINE]).sum(axis=1), -1, 1)))[:, None]),
                              dPx=p[0], dPy=p[1], dPz=p[2], projected=p@direction,
                              velocity_projected=integral(vel)@direction,
                              orientation_projected=integral(geom)@direction))
        np.testing.assert_allclose(band_sum, expected, atol=2e-11, rtol=0)
        balances.append(dict(time=time, retrieved=.05*time, dP=np.linalg.norm(expected),
                             dPx=expected[0], dPy=expected[1], dPz=expected[2],
                             velocity_projected=mu*w@vel@direction,
                             orientation_projected=mu*w@geom@direction,
                             closure=np.linalg.norm(band_sum-expected)))
        qp = np.arange(.0125, wet, .025)
        for name, k in (("coarse", COARSE), ("fine", FINE)):
            x, v, t = fields(nodes[k], qp)
            for qj, xx, vv in zip(qp, x, proj(t, v)):
                profiles.append(dict(time=time, mesh=name, from_tip=qj, x=xx[0], y=xx[1], z=xx[2],
                                     vperp_x=vv[0], vperp_y=vv[1], vperp_z=vv[2]))
    save(directory/"material_bands.csv", bands)
    save(directory/"momentum_balance.csv", balances)
    save(directory/"material_profiles.csv", profiles)
    onsets = []
    for l, r in zip(BORDERS[:-1], BORDERS[1:]):
        if r>4.35:
            continue  # This band is not fully immersed throughout the measurement.
        track = [b for b in bands if b["q0"]==l]
        for name, spread in (("shape_rms", "shape_ref_spread"), ("vperp_rms", "vperp_ref_spread")):
            # Engineering detection threshold, not a physical wave-front speed.
            base = track[0]
            flags = [b[name]-base[name] > max(.002, 2*(base[spread]+b[spread])) for b in track]
            first = next((i for i in range(len(flags)-1) if flags[i] and flags[i+1]), None)
            onsets.append(dict(q0=l, q1=r, metric=name, baseline=base[name],
                               first_time=track[first]["time"] if first is not None else "",
                               at_first=track[first][name] if first is not None else "",
                               peak=max(b[name] for b in track)))
    save(directory/"growth_onsets.csv", onsets)
    return bands, balances, profiles


def plot(directory, bands, balances, profiles):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 3, figsize=(11, 5.3), sharex=True, sharey="row", layout="constrained")
    for col, time in enumerate((42., 45., 48.)):
        for name, style in (("coarse", "-"), ("fine", "--")):
            rows = [r for r in profiles if r["time"]==time and r["mesh"]==name]
            for ax, key in zip(axes[:, col], ("z", "vperp_z")):
                ax.plot([r["from_tip"] for r in rows], [r[key] for r in rows], style, label=name)
                ax.grid(alpha=.2)
        axes[0, col].set_title(f"{time:.0f} s")
        axes[1, col].set_xlabel("Material distance from free tip (m)")
    axes[0, 0].set_ylabel("Elevation (m)")
    axes[1, 0].set_ylabel("Vertical part of transverse velocity (m/s)")
    axes[0, 0].legend()
    fig.savefig(directory/"material_profiles.png", dpi=145)
    plt.close(fig)
    fig, axes = plt.subplots(3, 1, figsize=(9, 7), sharex=True, layout="constrained")
    times = [r["time"] for r in balances]
    for ax, key, title, scale in zip(axes, ("shape_rms", "vperp_rms", "projected"),
                                    ("Shape difference (mm RMS)", "Transverse velocity difference (mm/s RMS)",
                                     "Contribution along whole-line momentum error (kg m/s)"), (1000, 1000, 1)):
        grid = np.full((len(BORDERS)-1, len(times)), np.nan)
        for r in bands:
            grid[np.searchsorted(BORDERS, r["q0"]), times.index(r["time"])] = r[key]*scale
        signed = key=="projected"
        edges = np.r_[times[0]-.1, np.array(times)+.1]
        vmax = np.nanmax(np.abs(grid))
        img = ax.pcolormesh(edges, BORDERS, grid, cmap="RdBu_r" if signed else "viridis",
                            vmin=-vmax if signed else 0, vmax=vmax)
        wet_boundary = 6.75-.05*np.array(edges)
        ax.fill_between(edges, wet_boundary, BORDERS[-1]+.02, color="white")
        ax.plot(times, [6.75-.05*t for t in times], color="black", lw=.9)
        ax.set_ylim(0, BORDERS[-1])
        ax.set(ylabel="From tip (m)", title=title)
        fig.colorbar(img, ax=ax, pad=.015)
    axes[-1].set_xlabel("Time (s)")
    fig.savefig(directory/"material_history.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--plot", action="store_true")
    args = p.parse_args()
    data = analyze(args.directory)
    if args.plot:
        plot(args.directory, *data)
