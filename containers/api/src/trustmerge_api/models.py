"""Request and response models. These define the OpenAPI contract the frontend uses."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CellStatus = Literal[
    "auto_accepted",
    "needs_review",
    "unresolved",
    "reviewer_accepted",
    "reviewer_edited",
    "reviewer_unresolved",
]
ConfidenceSource = Literal["model", "agreement"]


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    runs: int


class RouteMetrics(BaseModel):
    method: str
    route: str = Field(description='Route template, e.g. "/api/runs/{run_id}/cells".')
    requests: int
    server_errors: int = Field(description="Responses with status 500 or above.")
    latency_ms_p50: float = Field(description="Median latency of the latest `latency_window` requests.")
    latency_ms_p95: float = Field(
        description="95th percentile latency of the latest `latency_window` requests."
    )
    latency_ms_max: float = Field(description="Slowest request since start.")


class Metrics(BaseModel):
    """What this API process has served since it started (on Cloud Run: this instance)."""

    started_at: datetime
    uptime_s: float
    requests: int
    by_status: dict[str, int] = Field(description="Responses per HTTP status code.")
    routes: list[RouteMetrics]
    decisions_recorded: dict[str, int] = Field(description="Reviewer decisions recorded, per action.")
    latency_window: int = Field(description="Latest requests per route that p50 and p95 cover.")


class SchemaAttribute(BaseModel):
    name: str
    title: str
    type: str
    description: str
    required: bool


class SourceColumn(BaseModel):
    name: str = Field(description="The column's name in the source's CSV.")
    attribute: str | None = Field(description='The attribute it was mapped to ("id" for record IDs).')


class SourceCount(BaseModel):
    name: str
    n_records: int
    columns: list[SourceColumn] | None = Field(
        default=None,
        description="For the source a run added with the upload pipeline: its columns and their attributes.",
    )


class Counts(BaseModel):
    total: int
    auto_accepted: int
    needs_review: int
    unresolved: int
    reviewed: int = Field(description="Cells with a reviewer decision, whatever their auto status.")
    pending_review: int = Field(description="needs_review cells without a reviewer decision yet.")


class AttributeCounts(Counts):
    attribute: str


class SplitScores(BaseModel):
    """One split of the madi-score-fusion output. Extra fields from the scorer are kept."""

    model_config = ConfigDict(extra="allow")

    overall_accuracy_all_gold: float | None = None
    overall_accuracy_evaluated: float | None = None
    gold_coverage: float | None = None
    attribute_cell_coverage: float | None = None
    n_gold: int | None = None
    gold_cells_gradeable: int | None = None
    per_attribute_accuracy_all_gold: dict[str, float] = Field(default_factory=dict)
    per_attribute_accuracy_evaluated: dict[str, float] = Field(default_factory=dict)


class RunInfo(BaseModel):
    run_id: str
    method: str
    description: str
    created_at: str | None
    is_sample: bool
    n_entities: int
    n_cells: int
    confidence_source: ConfidenceSource
    threshold: float = Field(
        description=(
            "In /runs: the run's default threshold (its run.json `threshold`, else the server's default). "
            "In /runs/{id}: the threshold applied."
        )
    )
    default_threshold: float = Field(
        description="The run's own default threshold, applied when a request passes none (see `threshold`)."
    )
    added_source: str | None = Field(
        default=None, description="The source the upload pipeline added to make this run, if it did."
    )
    started_from: Literal["app", "terminal"] | None = Field(
        default=None, description="Where that upload run was started."
    )


class RunSummary(RunInfo):
    attributes: list[str]
    sources: list[SourceCount]
    counts: Counts
    per_attribute: list[AttributeCounts]
    scores: dict[str, SplitScores] | None = Field(
        description="madi-score-fusion output keyed by split (validation, test), if present."
    )


class CandidateOut(BaseModel):
    record_id: str
    source: str
    value: str
    score: float | None


class OptionOut(BaseModel):
    value: str
    sources: list[str] = Field(
        description=(
            "Sources that give this value. An option with `support` 0 and sources is credited but "
            "not agreement: for key people, a list that combines those sources' lists (none gives it "
            "whole, and each backs it by construction); for another attribute, a source's broad label "
            "that fusion maps to this value (an industry). Show them without a share."
        )
    )
    record_ids: list[str] = Field(description="Records behind `sources`.")
    support: int = Field(
        description=(
            "Distinct sources whose own value agrees with this one, counted like the cell's `support` "
            "(two records of one source are one source); 0 for a value no source gives. A source "
            "credited in `sources` through a broad label is not counted."
        )
    )
    share: float = Field(description="`support` divided by the cell's `n_sources`.")
    score: float | None
    is_selected: bool


class DecisionIn(BaseModel):
    cell_id: str
    action: Literal["accept", "edit", "unresolved"]
    value: str | None = Field(
        default=None,
        description="accept: the chosen value (defaults to the fused value). edit: required.",
    )
    reviewer: str = Field(default="anonymous", max_length=100)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _edit_needs_value(self) -> DecisionIn:
        if self.action == "edit" and not (self.value or "").strip():
            raise ValueError("an edit decision needs a non-empty value")
        return self


class DecisionOut(BaseModel):
    decision_id: str
    run_id: str
    cell_id: str
    cluster_id: str
    attribute: str
    action: Literal["accept", "edit", "unresolved"]
    value: str | None
    previous_value: str
    fusion_decision: Literal["accept", "review", "unresolved"] = Field(
        description="The run's own label for the cell when the reviewer acted, at its default threshold."
    )
    reviewer: str
    note: str | None
    created_at: str


class CellOut(BaseModel):
    cell_id: str
    entity_key: str
    cluster_id: str
    entity_name: str
    attribute: str
    fused_value: str
    confidence: float | None
    confidence_source: ConfidenceSource
    support: int
    n_sources: int
    auto_status: CellStatus
    final_status: CellStatus
    final_value: str
    evidence: str
    options: list[OptionOut]
    candidates: list[CandidateOut]
    decision: DecisionOut | None


class CellDetail(CellOut):
    final_sources: list[str] = Field(
        description=(
            "Distinct source names whose candidate values agree with the final value "
            "under the attribute rule (for key people: the lists it combines, when together "
            "they give every name), falling back to record IDs for unnamed sources. "
            "Empty when no candidate supports the final value."
        )
    )
    history: list[DecisionOut]


class CellPage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[CellOut]


class RecordCell(BaseModel):
    cell_id: str
    value: str
    status: CellStatus
    confidence: float | None


class RecordOut(BaseModel):
    entity_key: str
    cluster_id: str
    name: str
    sources: list[str]
    cells: dict[str, RecordCell]


class RecordPage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[RecordOut]


class EntityValue(BaseModel):
    attribute: str
    cell_id: str
    value: str
    status: CellStatus
    confidence: float | None
    confidence_source: ConfidenceSource
    support: int
    n_sources: int
    conflict: bool
    candidates: list[CandidateOut]


class EntityDetail(BaseModel):
    run_id: str
    record_id: str
    entity_key: str
    cluster_id: str
    name: str
    sources: list[str]
    record_ids: list[str]
    threshold: float
    values: list[EntityValue]


class ColumnPreview(BaseModel):
    name: str
    non_empty: int
    sample_values: list[str]
    suggested_attribute: str | None
    score: float


class SourcePreview(BaseModel):
    filename: str
    n_rows: int
    n_columns: int
    columns: list[ColumnPreview]
    unmapped_required: list[str]
