"""Recompute the table in README.md (next to this file) from the three runs' graded values, and check it.

Each *_cells.csv is the run's cells.csv: one row per graded validation value (614), with the fused value, its
confidence and whether the benchmark's scorer counts it correct. 37 of them have no confidence in every run (no
source value in their cluster, or no cluster), so the confidence measures use the other 577. The upper bound on the
error of the accepted values is fusion's own (one-sided 95%, `fusion_engine.agreement.error_upper_bound`), and the
intervals resample whole companies (`bootstrap_by_cluster`, 2,000 samples, seed 0), so this needs the fusion
environment. It takes a minute or two:

    containers/fusion/docker-shell.sh python /repo/docs/evidence/ms4-jev/compare.py    # from the repo root

Every number in the README's table is asserted below, so the script fails loudly if a file changes.
"""

from pathlib import Path

import pandas as pd
from sklearn.metrics import roc_auc_score

from fusion_engine.agreement import bootstrap_by_cluster, error_upper_bound

HERE = Path(__file__).parent
RUNS = {"tuned": "tuned_cells.csv", "jev before": "jev_before_cells.csv", "jev after": "jev_after_cells.csv"}
BOUNDS = (0.05, 0.06, 0.08, 0.10)
TOP = 50
N_BOOT, SEED = 2000, 0


def auc(cells: pd.DataFrame, confidence: str = "confidence", correct: str = "correct") -> float:
    return roc_auc_score(cells[correct], cells[confidence])


def most_accepted(scored: pd.DataFrame, bound: float) -> tuple[int, int]:
    """The most values accepted, cutting only between different confidences, with the bound at or under `bound`."""
    best = (0, 0)
    wrong = 0
    for k, (conf, correct) in enumerate(zip(scored["confidence"], scored["correct"], strict=True), start=1):
        wrong += not correct
        if k < len(scored) and scored["confidence"].iloc[k] == conf:
            continue
        if error_upper_bound(wrong, k) <= bound:
            best = (k, wrong)
    return best


def top(scored: pd.DataFrame) -> tuple[float, int, int]:
    """The 50 most confident values, with every value tied at the cut kept in, so row order cannot matter."""
    cut = scored["confidence"].iloc[TOP - 1]
    kept = scored[scored["confidence"] >= cut]
    return float(cut), len(kept), int((~kept["correct"]).sum())


def interval(cells: pd.DataFrame, stat) -> tuple[float, float]:
    lo, hi = bootstrap_by_cluster(cells, stat, n_boot=N_BOOT, seed=SEED, cluster_col="anchor_id")
    return round(lo, 3), round(hi, 3)


def summary(cells: pd.DataFrame) -> dict:
    scored = cells[cells["confidence"].notna()].sort_values("confidence", ascending=False, kind="stable")
    at_75 = scored[scored["confidence"] >= 0.75]
    return {
        "values": len(cells),
        "scored": len(scored),
        "accuracy": round(float(cells["correct"].mean()), 3),
        "auc": round(auc(scored), 3),
        "auc_95": interval(scored, auc),
        "top": top(scored),
        "at_0.75": (len(at_75), int((~at_75["correct"]).sum())),
        **{f"under_{round(b * 100)}%": most_accepted(scored, b) for b in BOUNDS},
    }


def differences(cells: dict[str, pd.DataFrame]) -> dict[str, tuple[float, tuple[float, float]]]:
    """AUC differences on the same values, with intervals that resample the same companies for both runs."""
    key = ["anchor_id", "attribute"]
    both = cells["tuned"][[*key, "confidence", "correct"]].rename(
        columns={"confidence": "c0", "correct": "k0"}
    )
    for i, name in enumerate(("jev before", "jev after"), start=1):
        part = cells[name][[*key, "confidence", "correct"]]
        both = both.merge(part.rename(columns={"confidence": f"c{i}", "correct": f"k{i}"}), on=key)
    both = both.dropna(subset=["c0", "c1", "c2"])
    out = {}
    for label, a, b in (("after - tuned", 2, 0), ("after - before", 2, 1), ("before - tuned", 1, 0)):

        def stat(d, a=a, b=b):
            return auc(d, f"c{a}", f"k{a}") - auc(d, f"c{b}", f"k{b}")

        out[label] = (round(stat(both), 3), interval(both, stat))
    return out


if __name__ == "__main__":
    cells = {name: pd.read_csv(HERE / file) for name, file in RUNS.items()}
    results = {name: summary(c) for name, c in cells.items()}
    diffs = differences(cells)
    for name, r in results.items():
        print(f"{name:11s} {r}")
    for label, d in diffs.items():
        print(f"AUC {label}: {d}")
    assert all((r["values"], r["scored"]) == (614, 577) for r in results.values())
    assert [results[n]["accuracy"] for n in RUNS] == [0.783, 0.779, 0.777]
    assert [results[n]["auc"] for n in RUNS] == [0.648, 0.665, 0.778]
    assert [results[n]["auc_95"] for n in RUNS] == [(0.591, 0.706), (0.605, 0.722), (0.725, 0.826)]
    assert [results[n]["top"] for n in RUNS] == [(0.75, 136, 3), (0.98, 50, 6), (0.95, 65, 2)]
    assert [results[n]["at_0.75"] for n in RUNS] == [(136, 3), (284, 33), (257, 16)]
    assert [results[n]["under_5%"] for n in RUNS] == [(0, 0), (0, 0), (0, 0)]
    assert [results["tuned"][f"under_{b}%"] for b in (6, 8, 10)] == [(136, 3)] * 3
    assert [results["jev before"][f"under_{b}%"] for b in (6, 8, 10)] == [(0, 0)] * 3
    assert [results["jev after"][f"under_{b}%"] for b in (6, 8, 10)] == [(129, 3), (199, 9), (312, 21)]
    assert diffs == {
        "after - tuned": (0.13, (0.056, 0.2)),
        "after - before": (0.113, (0.067, 0.162)),
        "before - tuned": (0.017, (-0.079, 0.111)),
    }
    print("All numbers in README.md match.")
