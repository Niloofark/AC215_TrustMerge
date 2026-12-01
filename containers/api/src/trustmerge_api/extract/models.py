"""The pasted-text extraction API contract."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EXTRACT_MAX_CHARS = 20_000
ExtractField = Literal["name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"]
DropReason = Literal[
    "quote_not_found", "value_not_in_quote", "name_not_in_text", "too_long", "empty", "duplicate", "invalid"
]
VALUE_MAX = {
    "name": 500,
    "founded": 100,
    "country": 200,
    "city": 200,
    "industry": 200,
    "assets": 100,
    "revenue": 100,
    "keypeople": 2000,
}
QUOTE_MAX = 300


class ExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=EXTRACT_MAX_CHARS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the text is empty")
        return value


class ExtractedValue(BaseModel):
    field: ExtractField
    value: str = Field(min_length=1)
    number: str | None = None
    quote: str = Field(min_length=1, max_length=QUOTE_MAX)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class DroppedValue(BaseModel):
    field: ExtractField
    reason: DropReason


class ExtractResponse(BaseModel):
    suggested_id: str = Field(pattern=r"^web-[0-9a-f]{10}$")
    fields: list[ExtractedValue]
    dropped: list[DroppedValue]
    model: str
    text_chars: int
