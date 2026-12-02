import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator

ExtractField = Literal["name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"]
JOB_ID = r"^[0-9a-f]{16}$"
SOURCE_NAME = r"^[a-z0-9]+(?:_[a-z0-9]+)*$"
_INVISIBLE = re.compile(r"[\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_JOINERS = re.compile(r"[\u200c\u200d]")


class CompanyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    founded: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=200)
    assets: str | None = Field(default=None, max_length=100)
    revenue: str | None = Field(default=None, max_length=100)
    keypeople: str | None = Field(default=None, max_length=2000)

    @field_validator("*")
    @classmethod
    def clean_company_value(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        cleaned = _INVISIBLE.sub("", value).strip()
        if info.field_name == "name" and not _JOINERS.sub("", cleaned).strip():
            raise ValueError("Enter a company name.")
        return cleaned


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
    job_url: str | None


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
    job_url: str | None
    card_polls: bool
    note: str
