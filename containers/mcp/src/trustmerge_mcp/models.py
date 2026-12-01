import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

ExtractField = Literal["name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"]
JOB_ID = r"^[0-9a-f]{16}$"
SOURCE_NAME = r"^[a-z0-9]+(?:_[a-z0-9]+)*$"
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def _clean_name(value: object) -> object:
    return _INVISIBLE.sub("", value) if isinstance(value, str) else value


class CompanyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
        BeforeValidator(_clean_name),
    ]
    founded: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=200)
    assets: str | None = Field(default=None, max_length=100)
    revenue: str | None = Field(default=None, max_length=100)
    keypeople: str | None = Field(default=None, max_length=2000)


class FoundValue(BaseModel):
    field: ExtractField
    value: str
    number: str | None = None
    quote: str


class LeftOut(BaseModel):
    field: ExtractField
    reason: str


class ExtractResult(BaseModel):
    kind: Literal["extract"] = "extract"
    fields: list[FoundValue]
    left_out: list[LeftOut]
    missing: list[ExtractField]
    model: str
    note: str = "Show these values to the user. Call update_company only after the user confirms them."


class UpdateStarted(BaseModel):
    kind: Literal["update_started"] = "update_started"
    job_id: str
    state: str
    stage: str
    replayed: bool
    retry_of: str | None
    source_name: str
    record_id: str
    job_url: str


class Candidate(BaseModel):
    source: str
    record_id: str
    value: str
    score: float | None


class FusedValue(BaseModel):
    attribute: str
    value: str
    status: str
    confidence: float | None
    conflict: bool
    candidates: list[Candidate]


class FusedRecord(BaseModel):
    run_id: str
    record_id: str
    cluster_id: str
    name: str
    sources: list[str]
    values: list[FusedValue]
    conflicts: list[str]


class JobProblem(BaseModel):
    code: str
    message: str


class UpdateStatus(BaseModel):
    kind: Literal["update"] = "update"
    job_id: str
    state: str
    stage: str
    finished: bool
    error: JobProblem | None
    run_id: str | None
    record: FusedRecord | None
    job_url: str
    card_polls: bool
    note: str
