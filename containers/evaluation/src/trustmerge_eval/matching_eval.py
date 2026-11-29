"""Matching evaluation: pair precision, recall and F1 of a membership.csv on the benchmark's labelled pairs.

A labelled pair (record_id_l, record_id_r) counts as predicted "match" when both records are in the same
cluster of the membership file. Records that are missing from the membership, or have an empty cluster_id,
are predicted "no match".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .config import PAIR_FILES, PAIR_SPLITS


def load_pairs(task_dir: Path, split: str) -> pd.DataFrame:
    """All labelled pairs of a split, with a `pair_file` column (forbes_2_dbpedia, forbes_2_fullcontact)."""
    frames = []
    for name in PAIR_FILES:
        path = task_dir / "input" / "entitymatching" / f"{name}_{PAIR_SPLITS[split]}.csv"
        df = pd.read_csv(path, header=None, names=["record_id_l", "record_id_r", "label"], dtype=str)
        df["label"] = df["label"].str.strip().str.lower().eq("true")
        df["pair_file"] = name
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def _prf(df: pd.DataFrame) -> dict[str, float | int]:
    tp = int((df["predicted"] & df["label"]).sum())
    fp = int((df["predicted"] & ~df["label"]).sum())
    fn = int((~df["predicted"] & df["label"]).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "pairs": len(df),
        "matches_in_gold": int(df["label"].sum()),
    }


class MembershipError(ValueError):
    """The membership file cannot be graded (a missing column, or a record without an id or listed twice)."""


def evaluate_membership(membership: pd.DataFrame, task_dir: Path, split: str) -> dict[str, Any]:
    """Pair-level scores, overall and per pair file, plus how many labelled records the membership covers."""
    missing = {"record_id", "cluster_id"} - set(membership.columns)
    if missing:
        raise MembershipError(f"membership lacks the column(s) {sorted(missing)}")
    if membership["record_id"].isna().any():
        raise MembershipError("membership has rows without a record_id")
    duplicated = membership["record_id"].astype(str).duplicated()
    if duplicated.any():
        raise MembershipError(
            f"membership lists {int(duplicated.sum())} record_id(s) more than once; "
            "each record needs one cluster"
        )
    # a record without a cluster_id is treated as unmatched (not as one shared "nan" cluster)
    known = membership.dropna(subset=["cluster_id"])
    cluster = dict(zip(known["record_id"].astype(str), known["cluster_id"].astype(str), strict=False))
    pairs = load_pairs(task_dir, split)
    left, right = pairs["record_id_l"].map(cluster), pairs["record_id_r"].map(cluster)
    pairs["predicted"] = left.notna() & (left == right)
    labelled = set(pairs["record_id_l"]) | set(pairs["record_id_r"])
    result = {
        "overall": _prf(pairs),
        "per_pair_file": {name: _prf(group) for name, group in pairs.groupby("pair_file")},
        "labelled_records_in_membership": len(labelled & set(cluster)) / len(labelled) if labelled else 0.0,
    }
    return result
