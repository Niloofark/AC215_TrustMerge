"""Fusion evaluation: score a run folder's fused.csv (with its membership.csv) on the MaDI-Bench fusion gold.

Uses the benchmark's own scorer (the vendored `_madi` package, byte-identical to the pinned commit), so the
numbers are the same as `madi-score-fusion` and comparable with the published pipelines P1-P4.
"""

from __future__ import annotations

import json
from pathlib import Path

from ._madi.fusion_score import load_table, score_fusion
from .config import TASK_SUBDIR

KEYS = ("overall_accuracy_all_gold", "overall_accuracy_evaluated", "gold_coverage", "attribute_cell_coverage",
        "gold_cells_total", "gold_cells_gradeable", "n_gold", "n_gold_evaluated", "per_attribute_accuracy_all_gold")


def task_dir(bench: str | Path) -> Path:
    path = Path(bench) / TASK_SUBDIR
    if not path.is_dir():
        raise FileNotFoundError(f"MaDI-Bench Companies task not found at {path}")
    return path


def evaluate_run(run_dir: str | Path, bench: str | Path, split: str) -> dict:
    """Official fusion scores of one run folder, plus a check against the scores.json the run wrote itself."""
    run_dir = Path(run_dir)
    fused = load_table(run_dir / "fused.csv")
    membership_path = run_dir / "membership.csv"
    membership = load_table(membership_path) if membership_path.is_file() else None
    official = score_fusion(task_dir(bench), fused, membership, split=split)
    result = {k: official[k] for k in KEYS if k in official}

    # The run may carry its own scores.json (fusion scores itself); report whether it agrees with this grader.
    own = run_dir / "scores.json"
    if own.is_file():
        reported = json.loads(own.read_text(encoding="utf-8")).get(split, {})
        if "overall_accuracy_all_gold" in reported:
            result["run_scores_json_agrees"] = bool(
                abs(reported["overall_accuracy_all_gold"] - result["overall_accuracy_all_gold"]) < 1e-12)
    return result
