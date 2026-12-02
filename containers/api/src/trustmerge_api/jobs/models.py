"""The job contract: request bodies, job status, errors and capabilities."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JOB_ID = r"^[0-9a-f]{16}$"
SOURCE_NAME = r"^[a-z0-9]+(?:_[a-z0-9]+)*$"  # same rule as ml-workflow's source_name(); at most 40 characters
IDEMPOTENCY_KEY = r"^[A-Za-z0-9_-]{8,128}$"

InputKind = Literal["batch", "single"]
MatchingMethod = Literal["splink", "jev"]
FusionMethod = Literal["tuned", "calibrated", "jev"]
JobState = Literal["queued", "running", "succeeded", "failed"]
JobStage = Literal["queued", "preparing", "matching", "merging", "fusing", "publishing", "done"]
ChunkState = Literal["queued", "running", "succeeded", "failed", "skipped"]
TargetColumn = Literal[
    "id", "name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"
]
WorkerErrorCode = Literal[
    "not_implemented",
    "mapping_incomplete",
    "ingestion_failed",
    "matching_failed",
    "merge_failed",
    "fusion_failed",
    "publish_failed",
    "publish_conflict",
    "stage_timeout",
    "worker_lost",
    "jev_unavailable",
    "jev_budget_exceeded",
    "jev_error",
]
ApiErrorCode = Literal[
    "idempotency_key_required",
    "job_not_found",
    "idempotency_conflict",
    "source_name_taken",
    "job_not_failed",
    "file_too_large",
    "too_many_rows",
    "too_many_columns",
    "request_invalid",
    "spec_invalid",
    "csv_unreadable",
    "csv_empty",
    "mapping_unknown_column",
    "mapping_duplicate_column",
    "mapping_duplicate_target",
    "mapping_missing_id",
    "mapping_no_attribute",
    "id_empty",
    "id_duplicate",
    "method_combination_unsupported",
    "jobs_disabled",
    "queue_unavailable",
    "method_unavailable",
    "text_too_long",
    "extract_disabled",
    "extract_unavailable",
    "extract_rate_limited",
    "extract_failed",
    "demo_closed",
    "quota_exceeded",
    "storage_unavailable",
    "missing_subject",
    "origin_forbidden",
]


class ColumnMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_column: str = Field(min_length=1, max_length=200)
    target_column: TargetColumn


class JobSpec(BaseModel):  # the `spec` part of POST /api/jobs/batch
    model_config = ConfigDict(extra="forbid")
    source_name: str = Field(pattern=SOURCE_NAME, max_length=40)
    mappings: list[ColumnMapping] = Field(min_length=2, max_length=50)  # unmapped columns are dropped
    matching_method: MatchingMethod = "splink"
    fusion_method: FusionMethod = "tuned"


class SingleEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, min_length=1, max_length=200)  # default: entry-<first 8 of job_id>
    name: str = Field(min_length=1, max_length=500)
    founded: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=200)
    assets: str | None = Field(default=None, max_length=100)
    revenue: str | None = Field(default=None, max_length=100)
    keypeople: str | None = Field(default=None, max_length=2000)


class SingleJobRequest(BaseModel):  # body of POST /api/jobs/single
    model_config = ConfigDict(extra="forbid")
    source_name: str = Field(default="single_entry", pattern=SOURCE_NAME, max_length=40)
    entry: SingleEntry
    matching_method: MatchingMethod = "splink"
    fusion_method: FusionMethod = "tuned"


class ChunkProgress(BaseModel):
    total: int = Field(ge=0)  # 0 until `preparing` has split the input
    queued: int = Field(ge=0)
    running: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)  # chunks not run because another chunk failed first


class JobError(BaseModel):
    code: WorkerErrorCode
    message: str = Field(max_length=500)  # from a fixed table; never stderr, paths or secrets


class JobStatus(BaseModel):  # what every job route returns
    job_id: str = Field(pattern=JOB_ID)
    input_kind: InputKind
    source_name: str
    filename: str | None  # batch: the uploaded file's name; single: None
    n_rows: int
    matching_method: MatchingMethod
    fusion_method: FusionMethod
    state: JobState
    stage: JobStage  # when failed: the stage that failed
    chunks: ChunkProgress
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    run_id: str | None  # set only when state == "succeeded"
    retry_of: str | None
    retry_available: bool = True  # False where the backend offers no retry (the on-demand cloud backend)
    error: JobError | None  # set only when state == "failed"


class JobPage(BaseModel):
    items: list[JobStatus]
    total: int


class MethodAvailability(BaseModel):
    available: bool
    reason: str | None = None  # why not, in plain words


class MatchingMethods(BaseModel):
    splink: MethodAvailability
    jev: MethodAvailability


class FusionMethods(BaseModel):
    tuned: MethodAvailability
    calibrated: MethodAvailability
    jev: MethodAvailability


class ExtractAvailability(BaseModel):
    available: bool
    reason: str | None = None
    model: str | None = None
    max_chars: int


class Capabilities(BaseModel):
    jobs_enabled: bool  # TM_JOBS_ENABLED on the API
    queue_reachable: bool  # Redis answered PING within 1 s
    workers: int  # live RQ workers
    jobs_available: bool
    browser_jobs: Literal[True] | None = None
    jev_demo: Literal[True] | None = None
    job_form_url: str | None = None
    max_upload_bytes: int  # 26_214_400, the same constant as the preview
    max_rows: int  # 20_000
    max_columns: int  # 50
    chunk_rows: int | None  # from the worker; None until a worker has started
    jev_max_rows: int  # TM_JEV_MAX_ROWS (2_000): the most rows a job that uses Jev may have
    matching: MatchingMethods
    fusion: FusionMethods
    extract: ExtractAvailability


class FieldError(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ApiError(BaseModel):
    code: ApiErrorCode
    message: str  # plain text
    errors: list[FieldError] | None = None  # only for request_invalid


class ErrorResponse(BaseModel):  # body of every 4xx and 5xx from a job route
    detail: ApiError
