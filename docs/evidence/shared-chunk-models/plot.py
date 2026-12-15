"""Draw both figures from the checked-in measurements."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MaxNLocator, PercentFormatter

HERE = Path(__file__).resolve().parent
COLORS = ("#40586d", "#087b74")
MODES = ("baseline", "shared")
COHORTS = (10069, 20000)
LABELS = ("Original\n10,069 rows", "Replay stress test\n20,000 rows")


def load(rows):
    return json.loads((HERE / f"results-{rows}.json").read_text())


def overview():
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.4), layout="constrained")
    x = np.arange(2)
    metrics = [
        (
            "Correct link",
            "correct",
            "with_counterpart",
            "of rows with a known DBpedia record",
        ),
        ("Wrong link", "wrong", "rows", "of all upload rows"),
    ]
    for ax, (title, numerator, denominator, unit) in zip(axes, metrics, strict=True):
        for index, mode in enumerate(MODES):
            values = [load(n)[mode]["upload"]["all"] for n in COHORTS]
            rates = [100 * v[numerator] / v[denominator] for v in values]
            bars = ax.bar(
                x + (index - 0.5) * 0.36,
                rates,
                width=0.33,
                color=COLORS[index],
                label=("Per chunk", "Shared")[index],
            )
            ax.bar_label(
                bars, labels=[f"{r:.2f}%" for r in rates], fontsize=9, padding=3
            )
        ax.set_title(title, loc="left", fontweight="bold")
        ax.set_ylabel(unit)
        ax.set_xticks(x, LABELS)
        ax.yaxis.set_major_formatter(PercentFormatter(xmax=100))
        ax.set_ylim(
            0, 100 if numerator == "correct" else max(1, ax.get_ylim()[1] * 1.2)
        )
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside lower center", ncol=2)
    fig.suptitle("DBpedia links after the final merge", fontweight="bold")
    fig.savefig(HERE / "upload-accuracy.png", dpi=160)
    plt.close(fig)


def by_chunk():
    fig, axes = plt.subplots(2, 1, figsize=(9, 5.8), layout="constrained")
    for ax, n, title in zip(axes, COHORTS, LABELS, strict=True):
        data = load(n)
        base, shared = (data[m]["upload"] for m in MODES)
        chunks = sorted(k for k in base if k.startswith("chunk-"))
        x = np.arange(1, len(chunks) + 1)
        ax.axhline(0, color="#687782", lw=1)
        for key, color, marker, offset, label in (
            ("correct", COLORS[1], "o", -0.11, "Correct links"),
            ("wrong", "#ad4d1f", "s", 0.11, "Wrong links"),
        ):
            delta = [shared[c][key] - base[c][key] for c in chunks]
            ax.vlines(x + offset, 0, delta, color=color, lw=2)
            ax.scatter(
                x + offset, delta, color=color, marker=marker, label=label, zorder=3
            )
        ax.set_title(title.replace("\n", " · "), loc="left", fontweight="bold")
        ax.set_ylabel("Shared minus per chunk\n(upload rows)")
        ax.set_xticks(
            x, [f"{i}\n({base[k]['rows']:,})" for i, k in zip(x, chunks, strict=True)]
        )
        ax.set_xlim(0.5, len(chunks) + 0.5)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True, min_n_ticks=3))
        lo, hi = ax.get_ylim()
        ax.set_ylim(min(-1, lo), max(1, hi))
    axes[-1].set_xlabel("Upload chunk (row count)")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside lower center", ncol=2)
    fig.suptitle("Which chunks gained or lost links?", fontweight="bold")
    fig.savefig(HERE / "chunk-changes.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    plt.rcParams.update(
        {"axes.spines.top": False, "axes.spines.right": False, "font.size": 10}
    )
    overview()
    by_chunk()
