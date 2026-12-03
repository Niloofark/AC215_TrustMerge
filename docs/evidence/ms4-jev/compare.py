"""Recompute the table in README.md (next to this file) from the three runs' graded values, and check it.

Each *_cells.csv is the run's cells.csv: one row per graded validation value (614), with the fused value, its
confidence and whether the benchmark's scorer counts it correct. The upper bound on the error of the accepted
values is fusion's own (one-sided 95%, `fusion_engine.agreement.error_upper_bound`), so this needs the fusion
environment:

    containers/fusion/docker-shell.sh python /repo/docs/evidence/ms4-jev/compare.py    # from the repo root

Every number in the README's table is asserted below, so the script fails loudly if a file changes.
"""

from pathlib import Path

import pandas as pd
from sklearn.metrics import roc_auc_score

from fusion_engine.agreement import error_upper_bound

HERE = Path(__file__).parent
RUNS = {"tuned": "tuned_cells.csv", "jev before": "jev_before_cells.csv", "jev after": "jev_after_cells.csv"}
BOUNDS = (0.05, 0.06, 0.08, 0.10)


def most_accepted(cells: pd.DataFrame, bound: float) -> tuple[int, int]:
    """The most values accepted, cutting only between different confidences, with the bound at or under `bound`."""
    best = (0, 0)
    wrong = 0
    for k, (conf, correct) in enumerate(zip(cells["confidence"], cells["correct"], strict=True), start=1):
        wrong += not correct
        if k < len(cells) and cells["confidence"].iloc[k] == conf:
            continue
        if error_upper_bound(wrong, k) <= bound:
            best = (k, wrong)
    return best


def summary(path: Path) -> dict:
    cells = pd.read_csv(path)
    scored = cells[cells["confidence"].notna()].sort_values("confidence", ascending=False, kind="stable")
    at_75 = scored[scored["confidence"] >= 0.75]
    return {
        "values": len(cells),
        "accuracy": round(float(cells["correct"].mean()), 3),
        "auc": round(roc_auc_score(scored["correct"], scored["confidence"]), 3),
        "wrong_in_top_50": int((~scored["correct"].head(50)).sum()),
        "at_0.75": (len(at_75), int((~at_75["correct"]).sum())),
        **{f"under_{round(b * 100)}%": most_accepted(scored, b) for b in BOUNDS},
    }


if __name__ == "__main__":
    results = {name: summary(HERE / file) for name, file in RUNS.items()}
    for name, r in results.items():
        print(f"{name:11s} {r}")
    assert all(r["values"] == 614 for r in results.values())
    assert [results[n]["accuracy"] for n in RUNS] == [0.783, 0.779, 0.777]
    assert [results[n]["auc"] for n in RUNS] == [0.648, 0.665, 0.778]
    assert [results[n]["wrong_in_top_50"] for n in RUNS] == [1, 6, 2]
    assert [results[n]["at_0.75"] for n in RUNS] == [(136, 3), (284, 33), (257, 16)]
    assert [results[n]["under_5%"] for n in RUNS] == [(0, 0), (0, 0), (0, 0)]
    assert results["jev after"]["under_6%"] == (129, 3)
    assert results["jev after"]["under_8%"] == (199, 9)
    assert results["jev after"]["under_10%"] == (312, 21)
    assert results["jev before"]["under_10%"] == (0, 0)
    assert [results["tuned"][f"under_{b}%"] for b in (6, 8, 10)] == [(136, 3)] * 3
    print("All numbers in README.md match.")
