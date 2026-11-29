"""Fusion evaluation: score a run folder's fused.csv (with its membership.csv) on the MaDI-Bench fusion gold.

Uses the benchmark's own scorer (the vendored `_madi` package, byte-identical to the pinned commit), so the
numbers are the same as `madi-score-fusion` and comparable with the published pipelines P1-P4.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._madi.fusion_gold import gold_version as _madi_gold_version
from ._madi.fusion_score import load_table, score_fusion
from .config import TASK_SUBDIR

KEYS = (
    "overall_accuracy_all_gold",
    "overall_accuracy_evaluated",
    "gold_coverage",
    "attribute_cell_coverage",
    "gold_cells_total",
    "gold_cells_gradeable",
    "n_gold",
    "n_gold_evaluated",
    "per_attribute_accuracy_all_gold",
)


def task_dir(bench: str | Path) -> Path:
    path = Path(bench) / TASK_SUBDIR
    if not path.is_dir():
        raise FileNotFoundError(f"MaDI-Bench Companies task not found at {path}")
    return path


class SplitMismatch(ValueError):
    """The run cannot be graded on the split asked for (another split, no gold, or an unreadable run.json)."""


def gold_version(bench: str | Path) -> str:
    """The fusion gold version, read and checked by the benchmark's own code (e.g. "v2"), as fusion records it."""
    return _madi_gold_version(task_dir(bench))


def run_split(run_dir: str | Path) -> str | None:
    """The split a run was fused on, from its run.json (None when the run has no run.json or does not say)."""
    info = Path(run_dir) / "run.json"
    if not info.is_file():
        return None
    try:
        return json.loads(info.read_text(encoding="utf-8")).get("split")
    except (
        ValueError,
        AttributeError,
    ) as err:  # ValueError covers bad JSON and bad UTF-8; AttributeError a non-object
        raise SplitMismatch(f"{info} is not a readable run.json ({err})") from err


def evaluate_run(run_dir: str | Path, bench: str | Path, split: str) -> dict[str, Any]:
    """Official fusion scores of one run folder, plus a check against the scores.json the run wrote itself.

    Refuses a run fused on another split: grading it against this split's gold would give a misleading number."""
    run_dir = Path(run_dir)
    fused_on = run_split(run_dir)
    if fused_on == "none":
        raise SplitMismatch(
            f"{run_dir.name} was fused without gold (--split none); there is nothing to grade"
        )
    if fused_on is not None and fused_on != split:
        raise SplitMismatch(
            f"{run_dir.name} was fused on the {fused_on!r} split; grade it with --split {fused_on}"
        )
    fused = load_table(run_dir / "fused.csv")
    membership_path = run_dir / "membership.csv"
    membership = load_table(membership_path) if membership_path.is_file() else None
    official = score_fusion(task_dir(bench), fused, membership, split=split)
    result = {k: official[k] for k in KEYS if k in official}

    # The run may carry its own scores.json (fusion scores itself); report whether it agrees with this grader.
    # No scores.json: no key. A scores.json that cannot be compared: None, with a note saying why.
    own = run_dir / "scores.json"
    if own.is_file():
        reported, problem = _reported_accuracy(own, split)
        if reported is None:
            result["run_scores_json_agrees"] = None
            result["run_scores_json_note"] = problem
        else:
            result["run_scores_json_agrees"] = abs(reported - result["overall_accuracy_all_gold"]) < 1e-12
    return result


def _reported_accuracy(path: Path, split: str) -> tuple[float | None, str | None]:
    """(accuracy, None) from a run's scores.json, or (None, reason) when it cannot be compared."""
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get(split, {}).get("overall_accuracy_all_gold")
    except (ValueError, AttributeError) as err:  # bad JSON or UTF-8, or not a JSON object per split
        return None, f"scores.json could not be read ({err})"
    if value is None:
        return None, f"scores.json has no overall_accuracy_all_gold for the {split} split"
    try:
        return float(value), None
    except (TypeError, ValueError):
        return None, f"scores.json has a non-numeric accuracy ({value!r})"
