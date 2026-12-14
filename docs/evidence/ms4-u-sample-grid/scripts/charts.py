"""Charts for the U_SAMPLE_PAIRS grid, from results.tsv: accuracy, peak memory and time against the cap."""
import csv, statistics as st, sys
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, FixedFormatter, NullLocator

src, dest = Path(sys.argv[1]), Path(sys.argv[2])
BLUE, ORANGE = "#257de0", "#f47230"
INK, INK2, GRID, REF = "#191919", "#666666", "#e6e6e6", "#8c8c8c"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False})
rows = list(csv.DictReader(open(src / "results.tsv"), delimiter="\t"))
by = defaultdict(list)
for r in rows:
    by[(r["dataset"], int(r["cap"]))].append(r)
caps = sorted({c for _, c in by})
TODAY = 100_000_000
grid_caps = [c for c in caps if c != TODAY]
ticks = grid_caps + [TODAY]
labels = [f"{c/1e6:g}M" + ("\n(chosen)" if c == 5_000_000 else "") for c in grid_caps] + ["100M\n(old)"]

POS = {c: i for i, c in enumerate(ticks)}

def axis(ax, title, ylabel):
    ax.set_xticks(range(len(ticks)), labels); ax.grid(axis="y", color=GRID, lw=0.8); ax.set_axisbelow(True)
    ax.set_title(title, loc="left", color=INK, fontsize=11, pad=10); ax.set_ylabel(ylabel); ax.set_xlabel("U_SAMPLE_PAIRS (one slot per value tried)")

def seeds(ax, ds, field, color, marker, today_label):
    xs, ys = [], []
    for c in grid_caps:
        vals = [float(r[field]) for r in by[(ds, c)]]
        ax.vlines(POS[c], min(vals), max(vals), color=color, lw=2, alpha=0.35)
        xs += [POS[c]] * len(vals); ys += vals
    ax.scatter(xs, ys, s=36, color=color, marker=marker, edgecolors="white", linewidths=1.5, zorder=3, label="one seed")
    t = float(by[(ds, TODAY)][0][field])
    ax.axhline(t, color=REF, lw=1.2, ls="--", zorder=1)
    ax.scatter([POS[TODAY]], [t], s=44, color=INK, marker="D", zorder=3)
    ax.annotate(today_label.format(t=t), (0, t), xytext=(0, 5), textcoords="offset points", color=INK2, fontsize=9)

fig, (a, b) = plt.subplots(1, 2, figsize=(12, 4.4))
seeds(a, "bench", "true_pairs", BLUE, "o", "old: {t:.0f}")
axis(a, "Benchmark: true pairs kept together (of 335)", "true pairs")
seeds(b, "upload", "own_record", ORANGE, "s", "old: {t:.0f}")
axis(b, "Upload chunk: rows linked to their own DBpedia record (of 1,881)", "rows")
fig.text(0.01, 0.01, "Each dot is one seed (5 per cap); the bar spans the worst to the best seed. The old setting does not sample, so it has one value.", color=INK2, fontsize=8.5)
fig.tight_layout(rect=(0, 0.04, 1, 1)); fig.savefig(dest / "accuracy.png", dpi=160); plt.close(fig)

tim = {(r["dataset"], int(r["cap"])): r for r in csv.DictReader(open(src / "timing.tsv"), delimiter="\t")}

def means(ax, field, unit_fmt, limit=None):
    for ds, color, marker, name in (("bench", BLUE, "o", "benchmark"), ("upload", ORANGE, "s", "upload chunk")):
        ys = [float(tim[(ds, c)][field]) for c in ticks]
        ax.plot(range(len(ticks)), ys, color=color, lw=2, marker=marker, ms=7, mec="white", mew=1.5, label=name, zorder=3)
        ax.annotate(unit_fmt(ys[-1]), (len(ticks) - 1, ys[-1]), xytext=(9, -3), textcoords="offset points", ha="left", color=INK, fontsize=9)
    ax.set_xlim(-0.5, len(ticks) - 0.1)
    if limit:
        ax.axhline(limit, color=REF, lw=1.2, ls="--"); ax.annotate("cloud worker limit: 10 GiB", (0, limit), xytext=(0, 5), textcoords="offset points", color=INK2, fontsize=9)
    ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, 0.80) if limit else (0, 1), labelcolor=INK)
    if limit: ax.set_ylim(0, 12)

fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.2))
means(a, "peak_gib", lambda v: f"{v:.1f} GiB", limit=10)
axis(a, "Peak memory of one run", "GiB")
means(b, "seconds", lambda v: f"{v:.0f} s")
axis(b, "Time of one run", "seconds")
fig.text(0.01, 0.01, "Seed 1, --workers 1, one process on 6 cores with no memory limit. Benchmark: 3 pairs; upload chunk: 2,000 rows, 6 pairs, none from a saved model.", color=INK2, fontsize=8.5)
fig.tight_layout(rect=(0, 0.04, 1, 1)); fig.savefig(dest / "memory_time.png", dpi=160); plt.close(fig)
print("charts written to", dest)
