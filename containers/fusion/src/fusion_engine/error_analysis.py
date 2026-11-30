"""Error analysis: why is a fused value wrong? (team guide, section 7)

Categories, assigned in this order:
    correct
    cluster_error    pipeline clusters only: the correct value is among the GOLD cluster's normalized
                     candidates but not among our cluster's (matching left a record out, or no cluster)
    unrecoverable    the correct value is in no source record of the gold cluster, raw or normalized
                     (with gold v2 this should be rare: it points to an incomplete gold cluster or a value
                     that needs a taxonomy mapping the lenient check cannot see)
    normalization    the correct value appears in a raw source value but not after normalization
    wrong_candidate  the correct value is among the candidates, but the rule chose another one
                     -> the headroom of a better per-value fusion model
    empty_output     the correct value is among the candidates, but no value was output

Also: oracle ceiling = share of graded cells whose correct value is among the candidates.
"""

from __future__ import annotations

import pandas as pd

CATEGORIES = ["correct", "cluster_error", "unrecoverable", "normalization", "wrong_candidate", "empty_output"]


def categorize_row(r, clusters: str) -> str:
    """The categories are disjoint; the checks follow the order in the module docstring."""
    if r["correct"]:
        return "correct"
    in_ours = bool(r["gold_in_candidates"])
    if in_ours:  # the correct value was available to fusion
        return "wrong_candidate" if r["chosen_value"] is not None else "empty_output"
    if clusters == "pipeline" and bool(r.get("gold_in_gold_cluster", False)):
        return "cluster_error"
    if bool(r.get("gold_in_raw", False)):
        return "normalization"
    return "unrecoverable"


def categorize(cells: pd.DataFrame, clusters: str) -> pd.Series:
    return cells.apply(lambda r: categorize_row(r, clusters), axis=1).rename("error_category")


def breakdown(cells: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """Counts and shares per category, overall and per attribute."""
    counts = cells["error_category"].value_counts().reindex(CATEGORIES, fill_value=0)
    overall = {
        c: {"count": int(n), "share": float(n / len(cells)) if len(cells) else 0.0} for c, n in counts.items()
    }
    per_attr = pd.crosstab(cells["attribute"], cells["error_category"], normalize="index").reindex(
        columns=CATEGORIES, fill_value=0.0
    )
    return overall, per_attr
