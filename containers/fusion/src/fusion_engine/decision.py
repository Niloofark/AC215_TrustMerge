"""Fusion decisions: the per-value output of the fusion engine.

Every fused value becomes one FusionDecision, written to data/runs/<run_id>/fusion_decisions.jsonl.
The API ignores this file: it recomputes confidence from candidates.csv with the same formula and applies the
threshold set in the app. The file is kept for evaluation and audit (fusion's own tolerance-based decisions).
Format: docs/shared_formats/fusion_decision.schema.json (schema_version 1). Changes are agreed with the team.

Not to be confused with a *review*: what a person does in the app (reviews.jsonl, owned by the API).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Literal

from . import __version__
from .config import SCHEMA_VERSION
from .rules import norm_text

Decision = Literal["accept", "review", "unresolved"]
ConfidenceType = Literal["agreement", "calibrated", "jev"]


@dataclass
class CandidateView:
    value: str
    sources: list[str]
    record_ids: list[str]
    score: float | None = None  # per-candidate probability; filled by learned models in MS3


@dataclass
class FusionDecision:
    run_id: str
    cluster_id: str
    attribute: str
    candidates: list[CandidateView]
    chosen_value: str | None
    supporting_sources: list[str]
    method: str  # e.g. "rule:voting", "rule:favour_sources[dbpedia>forbes>fullcontact]"
    confidence: float | None  # agreement share in MS2; calibrated probability in MS3
    confidence_type: ConfidenceType = "agreement"
    decision: Decision = "review"
    reason: str = ""
    tolerance: float | None = None
    threshold: float | None = None
    model_version: str = f"fusion-engine {__version__}"
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def decide(confidence: float | None, chosen_value: str | None, threshold: float | None) -> Decision:
    """Three-way decision. No value -> unresolved; confidence >= threshold -> accept; otherwise review.
    threshold None (no threshold meets the tolerance) -> nothing is auto-accepted.
    Confidence 0.0 means "no candidate supports the value" (e.g. only ambiguous industry labels, see
    train.chosen_confidence) and is never accepted, whatever the threshold."""
    if chosen_value is None:
        return "unresolved"
    if threshold is None or confidence is None or confidence <= 0:
        return "review"
    return "accept" if confidence >= threshold else "review"


NUMERIC_OR_DATE = {"assets", "revenue", "founded"}


def explain(
    cands: list[CandidateView],
    chosen: str | None,
    confidence: float | None,
    agreeing: int | None = None,
    total_sources: int | None = None,
    weak_sources: int = 0,
    attribute: str | None = None,
) -> str:
    """Short, template-based reason shown to reviewers (no model-generated text)."""
    if chosen is None:
        return "No source provides a value."
    if total_sources is None:
        total_sources = len({s for c in cands for s in c.sources})
    if agreeing is None:
        agreeing = next((len(c.sources) for c in cands if norm_text(c.value) == norm_text(chosen)), 0)
    conf = f" Confidence {confidence:.2f}." if confidence is not None else ""
    if len(cands) == 1:
        if agreeing < total_sources:  # the same value, but some sources do not count as support
            missing = total_sources - agreeing
            who = "it does" if total_sources == 1 else f"{missing} of them {'does' if missing == 1 else 'do'}"
            why = " (a vague label)" if weak_sources >= missing else ""
            givers = f"All {total_sources} sources give" if total_sources > 1 else "Only one source gives"
            head = f"{givers} this value, but {who} not count as support{why}."
        else:
            head = (
                f"All {total_sources} sources agree."
                if total_sources > 1
                else "Only one source provides a value."
            )
        return head + conf
    if agreeing == total_sources:  # same fact, written differently ("Crédit"/"Credit", or numbers within 2%)
        how = "within tolerance" if attribute in NUMERIC_OR_DATE else "written slightly differently"
        return f"All {total_sources} sources agree ({how}).{conf}"
    return f"{len(cands)} different values; {agreeing} of {total_sources} sources support the chosen value.{conf}"
