"""The `calibrated` fusion method (MS3): the tuned rules pick each value, the trained model gives its confidence.

Used by fusion-run (`--method calibrated --model <model folder>`). The model folder comes from fusion-train and
holds the model, the tuned rules it was trained with, and the thresholds frozen on validation.

    1. every candidate value gets P(correct) from the model -> the `score` column of candidates.csv, which the
       API already uses instead of agreement
    2. the confidence of a fused value = the highest score among candidates stating the same fact
    3. accept when the confidence reaches the frozen threshold of the chosen tolerance; otherwise review;
       no value -> unresolved (decision.decide, unchanged)
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .decision import FusionDecision, explain
from .features import SchemaChecks, build_features
from .model import ConfidenceModel
from .rules import norm_text
from .train import chosen_confidence

log = logging.getLogger(__name__)
Key = tuple[str, str]


def schema_checks(bench: str | Path) -> SchemaChecks | None:
    """Value checks from the benchmark's target schema; None (all values pass) when the files are missing."""
    try:
        return SchemaChecks.from_bench(bench)
    except FileNotFoundError:
        log.warning("target schema not found under %s: the `valid` clue is 1 for every value", bench)
        return None


def score_candidates(
    cands: pd.DataFrame, membership: pd.DataFrame, model: ConfidenceModel, checks: SchemaChecks | None
) -> pd.Series:
    """P(correct) for every candidate row (same index as `cands`)."""
    feats = build_features(cands, checks, membership)
    return pd.Series(model.predict(feats).round(4), index=cands.index, name="score")


def apply_scores(decisions: dict[Key, FusionDecision], cands: pd.DataFrame, model_version: str) -> None:
    """Replace each decision's agreement confidence by the calibrated one, in place."""
    weak = cands["weak"].astype(bool) if "weak" in cands.columns else pd.Series(False, index=cands.index)
    groups = {k: g for k, g in cands.assign(_weak=weak).groupby(["cluster_id", "attribute"])}
    for key, d in decisions.items():
        g = groups.get(key)
        if g is None:
            continue
        conf = chosen_confidence(d.attribute, d.chosen_value, g["value"], g["score"], g["_weak"])
        d.confidence = None if pd.isna(conf) else round(float(conf), 4)
        d.confidence_type = "calibrated"
        d.model_version = model_version
        best = {}
        for v, s in zip(g["value"], g["score"], strict=True):
            best[norm_text(v)] = max(best.get(norm_text(v), 0.0), float(s))
        for view in d.candidates:
            view.score = best.get(norm_text(view.value))
        d.reason = explain(
            d.candidates,
            d.chosen_value,
            d.confidence,
            len(d.supporting_sources),
            len(set(g["source"])),
            int(g.loc[g["_weak"], "source"].nunique()),
            d.attribute,
        )
