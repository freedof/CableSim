"""Plot the F25-3a tension-only baseline and export points for the future table reader."""
import argparse
import csv
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="original/runs/tension_only/input.json")
    parser.add_argument("history", type=Path, help="edges_history.csv from the original run")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cfg = json.loads(args.input.read_bytes())
    ea = cfg["line"]["EA"]
    if (cfg["model"].get("compression") != "tension-only" or cfg["line"].get("sections")
            or not math.isfinite(ea) or ea <= 0):
        raise ValueError("Expected a uniform tension-only, constant EA reference")
    strain, tension = [], []
    with args.history.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            e, t = float(row["strain"]), float(row["tension"])
            if not (math.isfinite(e) and math.isfinite(t) and
                    math.isclose(t, ea*max(0., e), rel_tol=1e-5, abs_tol=1e-12)):
                raise ValueError("Unexpected axial response at step " + row["step"])
            if e >= 0.:
                strain.append(e*100.)
                tension.append(t)

    peak = max(strain)
    if peak <= 0.:
        raise ValueError("The reference has no tensile samples")
    # Round the envelope outwards. Do not fit the rounded output or duplicate abscissae.
    step = 10. ** math.floor(math.log10(peak))
    limit = next(k*step for k in (1, 2, 5, 10, 20) if k*step >= 1.1*peak)
    x = [i*limit/5 for i in range(6)]
    y = [ea*p/100 for p in x]
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "force_strain.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["strain_percent", "force_N"])
        writer.writerows((format(p, ".15g"), format(t, ".15g")) for p, t in zip(x, y))

    plt.rcParams.update({"font.sans-serif": ["Microsoft YaHei", "Noto Sans CJK SC", "DejaVu Sans"],
                         "font.size": 11, "axes.spines.top": False, "axes.spines.right": False})
    fig, ax = plt.subplots(figsize=(9, 5.3), layout="constrained")
    ax.set_title(f"纯轴向 DER  |  线性材料对照    EA = {ea:,.0f} N", loc="left", pad=18, fontsize=15)
    ax.set(xlabel="伸长率 (%)", ylabel="张力 (N)", xticks=x)
    ax.grid(color="#e0e6ed")
    ax.set_axisbelow(True)
    ax.plot(x, y, color="#185787", lw=2, label="按旧 EA 生成的线性关系")
    ax.scatter(strain, tension, color="#db6824", s=10, label=f"旧版计算值 ({len(strain):,} 点)")
    ax.scatter(x, y, s=62, edgecolors="#185787", facecolors="white", zorder=4, lw=2,
               label="待导入的 CSV 取点")
    ax.annotate(f"旧算例最大值\n{peak:.6g}%  /  {max(tension):.6g} N", xy=(peak, max(tension)),
                xytext=(12, -62), textcoords="offset points", color="#873c13",
                arrowprops={"arrowstyle": "->", "color": "#873c13"})
    ax.legend(frameon=False, loc="upper left")
    fig.savefig(args.output / "force_strain.png", dpi=150)


if __name__ == "__main__":
    main()
