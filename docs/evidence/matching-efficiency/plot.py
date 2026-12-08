"""Draw the measured wall times and the stages where known DBpedia links were missed."""

import json
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "results.json").read_text())
ARMS = ["baseline", "early", "reuse", "both"]
NAMES = [
    "Current matcher",
    "Early training check",
    "Reuse reference scores¹",
    "Both changes",
]
COLORS = ["#76889b", "#2b6697", "#168177", "#183e5d"]
plt.rcParams.update(
    {
        "font.size": 10,
        "font.family": "DejaVu Sans",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "axes.axisbelow": True,
        "text.color": "#172c3d",
        "axes.labelcolor": "#355064",
        "xtick.color": "#355064",
        "ytick.color": "#263e51",
        "savefig.facecolor": "white",
    }
)


def draw_time():
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4), sharey=True)
    max_seconds = max(
        r["seconds"] for key in ("10069", "20000") for r in DATA[key]["runs"].values()
    )
    for ax, (size, title) in zip(
        axes,
        [("10069", "Original · 10,069 rows"), ("20000", "Replay · 20,000 rows")],
        strict=True,
    ):
        observations = [
            [r["seconds"] for r in DATA[size]["runs"].values() if r["arm"] == arm]
            for arm in ARMS
        ]
        values = [mean(s) for s in observations]
        ax.barh(range(4), values, color=COLORS, height=0.54)
        for y, (value, obs) in enumerate(zip(values, observations, strict=True)):
            if len(obs) > 1:
                ax.plot(
                    obs, [y] * len(obs), "o", color="#132d42", markersize=3, zorder=5
                )
            ax.text(
                max(obs) + 6,
                y,
                f"{value:,.0f} s",
                va="center",
                fontweight="bold",
                fontsize=10,
            )
        ax.grid(axis="x", color="#e3e9ed")
        ax.set_xlabel("Seconds, including merge")
        ax.set_title(title, loc="left", fontweight="bold", pad=13)
        ax.set_xlim(0, max_seconds * 1.2)
        ax.tick_params(length=0)
    axes[0].set_yticks(range(4), NAMES)
    axes[0].invert_yaxis()
    fig.subplots_adjust(left=0.21, right=0.98, top=0.76, bottom=0.25, wspace=0.13)
    fig.text(0.035, 0.94, "Matching time by method", fontsize=17, fontweight="bold")
    fig.text(
        0.035,
        0.865,
        "Same 2,000-row chunks, four cores and one matching process at a time.",
        fontsize=10,
    )
    fig.text(
        0.035,
        0.05,
        "Dots show the two runs. Bars show their mean.  ¹ Reuses reference candidates and their scores within the upload.",
        fontsize=9,
    )
    fig.savefig(HERE / "matching-time.png", dpi=150)
    plt.close(fig)


def draw_losses():
    stages = [
        "No direct candidate",
        "Below scoring cutoff",
        "Below link cutoff",
        "Lost one-to-one",
        "Cluster conflict",
    ]
    labels = [
        "Never became a candidate",
        "Below score output cutoff",
        "Below link cutoff",
        "Lost one-to-one selection",
        "Cluster source conflict",
    ]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5), sharey=True)
    for ax, (size, title) in zip(
        axes,
        [("10069", "Original · 10,069 rows"), ("20000", "Replay · 20,000 rows")],
        strict=True,
    ):
        matrix = DATA[size]["accuracy"]["matrix"]
        missed = [matrix[s]["wrong"] + matrix[s]["unmatched"] for s in stages]
        total = sum(missed)
        fractions = [v / total for v in missed]
        ax.barh(range(5), fractions, color="#397b83", height=0.55)
        for y, (val, count) in enumerate(zip(fractions, missed, strict=True)):
            ax.text(
                val + 0.012,
                y,
                f"{count:,}",
                va="center",
                fontsize=10,
                fontweight="bold",
            )
        ax.grid(axis="x", color="#e3e9ed")
        ax.set_xlim(0, 1.03)
        ax.xaxis.set_major_formatter(FuncFormatter(lambda x, pos: f"{x:.0%}"))
        ax.set_xlabel("Share of missed counterparts")
        ax.set_title(title, loc="left", fontweight="bold", pad=13)
        ax.tick_params(length=0)
    axes[0].set_yticks(range(5), labels)
    axes[0].invert_yaxis()
    fig.subplots_adjust(left=0.23, right=0.98, top=0.76, bottom=0.22, wspace=0.15)
    fig.text(
        0.035,
        0.94,
        "Where the matcher lost known counterparts",
        fontsize=17,
        fontweight="bold",
    )
    fig.text(
        0.035,
        0.865,
        "Each final miss appears once, at the first stage its direct link failed.",
        fontsize=10,
    )
    fig.text(
        0.035,
        0.035,
        "Counts include wrong links and unmatched rows with a known counterpart. Indirect matches recovered later are excluded.",
        fontsize=9,
    )
    fig.savefig(HERE / "missed-counterparts.png", dpi=150)
    plt.close(fig)


def draw_cutoffs():
    cutoffs = [0.25, 0.5, 0.75]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.35))
    for ax, (field, title) in zip(
        axes, [("correct", "Correct links"), ("wrong", "Wrong links")], strict=True
    ):
        for size, label, color, marker in [
            ("10069", "Original · 10,069 rows", "#2b6697", "o"),
            ("20000", "Replay · 20,000 rows", "#a55024", "s"),
        ]:
            observations = DATA[size]["borrowed_cutoff_sensitivity"]
            current = observations["0.5"][field]
            changes = [observations[str(c)][field] - current for c in cutoffs]
            ax.plot(cutoffs, changes, color=color, marker=marker, label=label)
        ax.axhline(0, color="#76889b", linewidth=0.8, zorder=0)
        ax.grid(axis="y", color="#e3e9ed")
        ax.set_xticks(cutoffs, ["0.25", "0.50 · current", "0.75"])
        ax.set_xlabel("Borrowed-model cutoff")
        ax.set_ylabel("Change in number of links")
        ax.set_title(title, loc="left", fontweight="bold")
        ax.tick_params(length=0)
        ax.margins(x=0.08, y=0.15)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.75, bottom=0.27, wspace=0.38)
    fig.text(
        0.035, 0.93, "How the cutoff changed matches", fontsize=17, fontweight="bold"
    )
    handles, names = axes[0].get_legend_handles_labels()
    fig.legend(handles, names, loc="lower center", ncol=2, frameon=False)
    fig.savefig(HERE / "cutoff-accuracy.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    draw_time()
    draw_losses()
    draw_cutoffs()
