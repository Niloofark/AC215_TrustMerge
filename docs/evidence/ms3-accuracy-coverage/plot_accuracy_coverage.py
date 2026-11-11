"""Draw accuracy_coverage.png: how many values each confidence model can auto-accept
while we stay 95% sure that at most 5% of them are wrong.

Reads curve_ms2_matcher.csv (next to this file) and the current model's curve,
../ms3-matching-one-per-source/curve_rules_pick.csv, and writes accuracy_coverage.png
(next to this file). Every number printed on the
chart is computed from the CSVs and checked below, so the figure fails loudly if
the data change.

Run:
    cd docs/evidence/ms3-accuracy-coverage    # from the repo root
    uv run --no-project --with matplotlib --with pandas python plot_accuracy_coverage.py
"""

from __future__ import annotations

from math import comb
from pathlib import Path
from typing import NamedTuple

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.axes import Axes  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

HERE = Path(__file__).resolve().parent
MS2_CSV = HERE / "curve_ms2_matcher.csv"
CURRENT_CSV = HERE.parent / "ms3-matching-one-per-source" / "curve_rules_pick.csv"
OUT_PNG = HERE / "accuracy_coverage.png"

N_GRADED = 614  # graded validation values
MIN_ACCEPTED = 20  # below this the bound is meaningless
X_MAX = 300
PROMISE = 0.05  # we auto-accept only while the 95% bound on the error is at most this
LOOSE_TOLERANCES = (0.08, 0.10)  # information only, chosen after the fact

# Palette from the dataviz skill (light surface). Blue = slot 1, orange = slot 2.
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
WASH = "#f0efec"
BLUE = "#2a78d6"  # MS2 model
ORANGE = "#eb6834"  # current model


class Point(NamedTuple):
    accepted: int
    wrong: int
    bound: float  # one-sided 95% upper bound on the error
    threshold: float
    error_rate: float  # observed share wrong


class Facts(NamedTuple):
    ms2_best: Point  # most accepted with bound <= 5%
    current_lowest: Point  # lowest bound of the current model
    current_needed: int  # accepted needed at the same wrong count to get under 5%
    current_loose: dict[float, Point]  # tolerance -> most accepted with bound <= tol


def load_curve(path: Path) -> pd.DataFrame:
    """Load one curve, drop rows with too few accepted values, add the wrong count."""
    curve = pd.read_csv(path)
    curve["wrong"] = (curve["error_rate"] * curve["accepted"]).round().astype(int)
    return curve[curve["accepted"] >= MIN_ACCEPTED].reset_index(drop=True)


def to_point(row: pd.Series) -> Point:
    return Point(int(row["accepted"]), int(row["wrong"]), float(row["error_ucb"]), float(row["threshold"]),
                 float(row["error_rate"]))


def most_accepted(curve: pd.DataFrame, tolerance: float) -> Point | None:
    """The row with the most accepted values whose bound is at most `tolerance`."""
    ok = curve[curve["error_ucb"] <= tolerance]
    return to_point(ok.loc[ok["accepted"].idxmax()]) if len(ok) else None


def lowest_bound(curve: pd.DataFrame) -> Point:
    return to_point(curve.loc[curve["error_ucb"].idxmin()])


def clopper_pearson_upper(wrong: int, n: int, alpha: float = 0.05) -> float:
    """One-sided Clopper-Pearson upper bound: the p where P(X <= wrong | n, p) = alpha."""
    lo, hi = 0.0, 1.0
    for _ in range(100):
        p = (lo + hi) / 2
        cdf = sum(comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(wrong + 1))
        lo, hi = (p, hi) if cdf > alpha else (lo, p)
    return (lo + hi) / 2


def accepted_needed(wrong: int, tolerance: float) -> int:
    """Fewest accepted values at which `wrong` errors give a bound of at most `tolerance`."""
    n = wrong + 1
    while clopper_pearson_upper(wrong, n) > tolerance:
        n += 1
    return n


def check(ok: bool, detail: object = "") -> None:
    """Stop with a message when a number on the figure no longer matches the data (unlike assert, also under -O)."""
    if not ok:
        raise SystemExit(f"accuracy_coverage: a number on the figure no longer matches the data {detail}".rstrip())


def compute_facts(ms2: pd.DataFrame, current: pd.DataFrame) -> Facts:
    """Compute every number shown on the chart and check that it matches the team's numbers."""
    for curve in (ms2, current):
        check(curve["accepted"].max() <= N_GRADED)

    ms2_best = most_accepted(ms2, PROMISE)
    check(ms2_best is not None)
    check((ms2_best.accepted, ms2_best.wrong) == (135, 2), ms2_best)
    check(abs(ms2_best.threshold - 0.957) < 1e-3, ms2_best)
    check(round(ms2_best.bound, 3) == 0.046, ms2_best)

    check(most_accepted(current, PROMISE) is None, "current model should not meet the 5% promise")
    low = lowest_bound(current)
    check((low.accepted, low.wrong) == (108, 2), low)
    check(abs(low.bound - 0.0571) < 1e-4, low)
    check(low.bound > PROMISE)
    check(round(low.error_rate, 3) == 0.019, low)  # observed 1.9%, but only 108 values

    # Cross-check: our own Clopper-Pearson bound reproduces the CSV's error_ucb.
    check(abs(clopper_pearson_upper(low.wrong, low.accepted) - low.bound) < 1e-6)
    needed = accepted_needed(low.wrong, PROMISE)
    check(needed == 124, needed)

    loose = {tol: most_accepted(current, tol) for tol in LOOSE_TOLERANCES}
    check(loose[0.08] is not None and (loose[0.08].accepted, loose[0.08].wrong) == (224, 11), loose)
    check(loose[0.10] is not None and (loose[0.10].accepted, loose[0.10].wrong) == (242, 16), loose)
    return Facts(ms2_best, low, needed, {t: p for t, p in loose.items() if p is not None})


def pick_font() -> str:
    """First sans-serif from a short list that ships a bold face (DejaVu Sans always does)."""
    bold = {f.name for f in font_manager.fontManager.ttflist if f.weight >= 700}
    for name in ("Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"):
        if name in bold:
            return name
    return "sans-serif"


def line_end(curve: pd.DataFrame) -> tuple[float, float]:
    last = curve[curve["accepted"] <= X_MAX].iloc[-1]
    return float(last["accepted"]), float(last["error_ucb"]) * 100


def leader(ax: Axes, x0: float, y0: float, x1: float, y1: float) -> None:
    ax.plot([x0, x1], [y0, y1], color=INK_2, lw=0.9, solid_capstyle="butt", zorder=4)


LINE_PT = 14.5  # vertical step between annotation lines, in points


def note(ax: Axes, x: float, y: float, heading: str, body: list[str], ha: str, va: str = "top",
         dx: float = 0) -> None:
    """Annotation block anchored at data point (x, y): bold heading, then regular lines, all in ink.

    va="top" hangs the block below y; va="bottom" stands it on y.
    """
    lines = [heading, *body]
    for i, text in enumerate(lines):
        step = i if va == "top" else len(lines) - 1 - i
        dy = -step * LINE_PT if va == "top" else step * LINE_PT
        ax.annotate(text, xy=(x, y), xytext=(dx, dy), textcoords="offset points", ha=ha,
                    va="top" if va == "top" else "bottom", fontsize=10.5 if i == 0 else 10,
                    fontweight="bold" if i == 0 else "normal", color=INK, zorder=6,
                    annotation_clip=False)


def draw(ms2: pd.DataFrame, current: pd.DataFrame, facts: Facts, out: Path) -> None:
    plt.rcParams.update({"font.family": pick_font(), "text.color": INK, "axes.edgecolor": AXIS})
    fig: Figure = plt.figure(figsize=(9.6, 6.2), facecolor=SURFACE)
    ax: Axes = fig.add_axes((0.075, 0.175, 0.745, 0.615), facecolor=SURFACE)
    left = 0.075  # figure-fraction left edge for the text above and below the plot

    # Frame: hairline solid grid, no box, plain-ink ticks.
    ax.set_xlim(15, X_MAX + 5)
    ax.set_ylim(0, 15)
    ax.set_xticks([20, 50, 100, 150, 200, 250, 300])
    ax.set_yticks([0, 5, 10, 15])
    ax.set_yticklabels(["0%", "5%", "10%", "15%"])
    ax.tick_params(axis="both", length=0, labelsize=10.5, labelcolor=INK_2, pad=6)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)

    # The promise: a light wash below 5% and a darker solid line at 5%.
    ax.axhspan(0, PROMISE * 100, color=WASH, zorder=0.5)
    ax.axhline(PROMISE * 100, color=INK_2, lw=1.4, zorder=2)

    # One line per model: 95% upper bound on the error, in percent.
    for curve, color in ((ms2, BLUE), (current, ORANGE)):
        shown = curve[curve["accepted"] <= X_MAX]
        ax.plot(shown["accepted"], shown["error_ucb"] * 100, color=color, lw=2.2,
                solid_joinstyle="round", solid_capstyle="round", zorder=3)

    ring = dict(markeredgecolor=SURFACE, markeredgewidth=1.6, zorder=7, clip_on=False)

    # MS2 model's best point under the promise.
    m = facts.ms2_best
    ax.plot([m.accepted], [m.bound * 100], "o", color=BLUE, markersize=10, **ring)
    leader(ax, m.accepted, m.bound * 100 - 0.4, m.accepted, 3.75)
    note(ax, m.accepted - 3, 3.55, "MS2 model meets it",
         [f"{m.accepted} accepted, {m.wrong} wrong",
          f"observed {m.error_rate:.1%}, bound {m.bound:.1%}"], ha="left")

    # Current model's lowest point: still above the promise.
    c = facts.current_lowest
    ax.plot([c.accepted], [c.bound * 100], "o", color=ORANGE, markersize=10, **ring)
    leader(ax, c.accepted, c.bound * 100 - 0.4, c.accepted, 3.75)
    note(ax, c.accepted + 3, 3.55, "Current model, best case",
         [f"{c.accepted} accepted, {c.wrong} wrong",
          f"observed {c.error_rate:.1%}, bound {c.bound:.1%}",
          f"needs {facts.current_needed} at 2 wrong to pass"], ha="right")

    # Looser limits, chosen after the fact: hollow diamonds on the current line.
    hollow = dict(marker="D", markerfacecolor=SURFACE, markeredgecolor=ORANGE, markeredgewidth=2.0,
                  markersize=9, linestyle="none", zorder=7, clip_on=False)
    p8, p10 = facts.current_loose[0.08], facts.current_loose[0.10]
    for p in (p8, p10):
        ax.plot([p.accepted], [p.bound * 100], **hollow)
    leader(ax, p8.accepted, p8.bound * 100 - 0.55, p8.accepted, 6.95)
    note(ax, p8.accepted - 3, 6.85, "If the limit were 8%",
         [f"{p8.accepted} accepted, {p8.wrong} wrong"], ha="left")
    leader(ax, p10.accepted, p10.bound * 100 + 0.55, p10.accepted, 11.05)
    note(ax, p10.accepted + 8, 11.15, "If the limit were 10%",
         [f"{p10.accepted} accepted, {p10.wrong} wrong"], ha="right", va="bottom")
    # The key sits in axes coordinates (top right of the plot), so it doesn't move with the data
    ax.plot([0.489], [0.94], transform=ax.transAxes, **hollow)
    ax.text(0.511, 0.94, "Looser limits, chosen after the fact. Not targets.", fontsize=10, transform=ax.transAxes,
            fontstyle="italic", color=INK, va="center", ha="left", zorder=6)

    # Direct labels at the line ends (text stays ink; the colored dot carries identity).
    for name, curve, color in (("MS2 model", ms2, BLUE), ("Current model", current, ORANGE)):
        x, y = line_end(curve)
        ax.plot([x], [y], "o", color=color, markersize=9, **ring)
        ax.annotate(name, xy=(x, y), xytext=(11, 0), textcoords="offset points", ha="left",
                    va="center", fontsize=10.5, fontweight="bold", annotation_clip=False)

    # Label for the 5% line, in the right margin.
    note(ax, X_MAX + 5, PROMISE * 100 + 0.8, "The promise:",
         ["95% sure at most", "5% are wrong"], ha="left", dx=8)

    # Titles, axis labels, footers.
    fig.text(left, 0.950, "The current model does not meet the 5% promise yet", fontsize=16.5,
             fontweight="bold", ha="left", va="center")
    fig.text(left, 0.903, "Validation split, 614 graded values, out-of-fold scores.", fontsize=10.5,
             color=INK_2, ha="left", va="center")
    fig.text(left, 0.874, "Bound = one-sided 95% upper bound (Clopper-Pearson) on the share of "
             "accepted values that are wrong.", fontsize=10.5, color=INK_2, ha="left", va="center")
    fig.text(left, 0.825, "95% upper bound on the error of the accepted values", fontsize=10.5,
             ha="left", va="center")
    ax.set_xlabel(f"Values auto-accepted (out of {N_GRADED} graded)", fontsize=10.5, labelpad=8)
    fig.text(left, 0.052, "Each point on a line is one confidence threshold: auto-accept every value "
             "scoring at or above it.", fontsize=9, color=INK_2, ha="left", va="center")
    fig.text(left, 0.024, "MS2 model: trained on MS2-matcher clusters. Current model: trained on "
             "current-matcher clusters (one record per source).", fontsize=9, color=INK_2,
             ha="left", va="center")

    fig.savefig(out, dpi=200, facecolor=SURFACE)
    plt.close(fig)


def main() -> None:
    ms2, current = load_curve(MS2_CSV), load_curve(CURRENT_CSV)
    facts = compute_facts(ms2, current)
    print(f"MS2: most accepted with bound <= 5%: {facts.ms2_best}")
    print(f"Current: lowest bound: {facts.current_lowest}; needs {facts.current_needed} accepted for <= 5%")
    for tol, p in facts.current_loose.items():
        print(f"Current: most accepted with bound <= {tol:.0%}: {p}")
    draw(ms2, current, facts, OUT_PNG)
    print(f"wrote {OUT_PNG}")


if __name__ == "__main__":
    main()
