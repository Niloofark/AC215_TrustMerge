"""Checks on a job request: the CSV, the column mapping, the source name and the methods.

Each check raises `JobRefusal` with the status and code the API answers with. No check opens a file or Redis.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass

import pandas as pd
from pydantic import ValidationError

from .models import (
    ApiErrorCode,
    Capabilities,
    ColumnMapping,
    FieldError,
    FusionMethod,
    JobSpec,
    MatchingMethod,
    SingleJobRequest,
    TargetColumn,
)

# Never a name for an uploaded source: the benchmark's own sources and the mapping file.
RESERVED_SOURCES = ("schema_mapping",)
SINGLE_COLUMNS: tuple[TargetColumn, ...] = (
    "id",
    "name",
    "founded",
    "country",
    "city",
    "industry",
    "assets",
    "revenue",
    "keypeople",
)


class JobRefusal(Exception):
    """A request the API refuses: the HTTP status, the `detail.code` and a plain message."""

    def __init__(self, status: int, code: ApiErrorCode, message: str, errors: list[FieldError] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.errors = errors


@dataclass(frozen=True)
class SingleInput:
    csv_bytes: bytes
    mappings: list[ColumnMapping]
    n_columns: int


def read_csv(raw: bytes, max_rows: int, max_columns: int) -> pd.DataFrame:
    """Check the header first, then parse at most one row past the limit."""
    try:
        header = next(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace")), strict=True))
    except (StopIteration, csv.Error):
        header = []
    if len(header) > max_columns:
        raise JobRefusal(
            413,
            "too_many_columns",
            f"The file has {len(header)} columns; a job takes at most {max_columns}.",
        )
    try:
        frame = pd.read_csv(
            io.BytesIO(raw),
            dtype=str,
            keep_default_na=False,
            encoding_errors="replace",
            index_col=False,
            nrows=max_rows + 1,
        )
    except pd.errors.EmptyDataError:
        raise JobRefusal(422, "csv_empty", "The file has no data rows.") from None
    except (pd.errors.ParserError, ValueError) as exc:
        raise JobRefusal(
            422, "csv_unreadable", f"The file could not be read as a CSV: {str(exc)[:200]}"
        ) from None
    if frame.empty:
        raise JobRefusal(422, "csv_empty", "The file has no data rows.")
    if len(frame) > max_rows:
        raise JobRefusal(
            413, "too_many_rows", f"The file has {len(frame):,} rows; a job takes at most {max_rows:,}."
        )
    return frame


def parse_spec(text: str) -> JobSpec:
    try:
        return JobSpec.model_validate_json(text)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "spec"
        raise JobRefusal(
            422, "spec_invalid", f"The job settings are not valid: {where}: {first['msg']}."
        ) from None


def check_mappings(mappings: Sequence[ColumnMapping], columns: Sequence[str]) -> None:
    known = set(columns)
    for mapping in mappings:
        if mapping.source_column not in known:
            raise JobRefusal(
                422, "mapping_unknown_column", f"The file has no column named '{mapping.source_column}'."
            )
    seen_columns: set[str] = set()
    seen_targets: set[str] = set()
    for mapping in mappings:
        if mapping.source_column in seen_columns:
            raise JobRefusal(
                422, "mapping_duplicate_column", f"Column '{mapping.source_column}' is mapped twice."
            )
        seen_columns.add(mapping.source_column)
        if mapping.target_column in seen_targets:
            raise JobRefusal(
                422,
                "mapping_duplicate_target",
                f"More than one column is mapped to '{mapping.target_column}'.",
            )
        seen_targets.add(mapping.target_column)
    if "id" not in seen_targets:
        raise JobRefusal(422, "mapping_missing_id", "No column is mapped to the company ID.")
    if seen_targets == {"id"}:
        raise JobRefusal(
            422,
            "mapping_no_attribute",
            "No column is mapped to a company attribute (name, founded, country, ...).",
        )


def check_ids(frame: pd.DataFrame, id_column: str, source_name: str) -> None:
    """Every row has an ID, and no two share one (after the `<source>:` prefix the worker adds)."""
    ids = frame[id_column].str.strip()
    empty = ids == ""
    if empty.any():
        row = int(empty.to_numpy().argmax()) + 1
        raise JobRefusal(
            422, "id_empty", f"Row {row} has an empty ID (the first row under the header is row 1)."
        )
    prefix = f"{source_name}:"
    full = ids.where(ids.str.startswith(prefix), prefix + ids)
    repeated = full.duplicated(keep="first")
    if repeated.any():
        second = int(repeated.to_numpy().argmax())
        first = int(full.to_numpy().tolist().index(full.iloc[second]))
        raise JobRefusal(422, "id_duplicate", f"Rows {first + 1} and {second + 1} have the same ID.")


def check_source_name(source_name: str, baseline_sources: Sequence[str]) -> None:
    if source_name in baseline_sources or source_name in RESERVED_SOURCES:
        raise JobRefusal(
            409,
            "source_name_taken",
            f"'{source_name}' is the name of a benchmark source. Choose another source name.",
        )


def check_combination(matching: MatchingMethod, fusion: FusionMethod) -> None:
    if matching == "jev" and fusion == "calibrated":
        raise JobRefusal(
            422,
            "method_combination_unsupported",
            "Calibrated fusion can't follow Jev matching: the calibrated model was trained on Splink scores.",
        )


def check_available(caps: Capabilities, matching: MatchingMethod, fusion: FusionMethod, n_rows: int) -> None:
    """The chosen methods are available now, and a Jev job is small enough for its budget."""
    for label, method in (
        (f"Matching with {matching}", caps.matching.splink if matching == "splink" else caps.matching.jev),
        (f"Fusion with {fusion}", getattr(caps.fusion, fusion)),
    ):
        if not method.available:
            raise JobRefusal(
                503, "method_unavailable", f"{label} is not available: {method.reason or 'no reason given'}"
            )
    if "jev" in (matching, fusion):
        check_jev_rows(n_rows, caps.jev_max_rows)


def check_jev_rows(n_rows: int, max_rows: int) -> None:
    if n_rows > max_rows:
        raise JobRefusal(
            503,
            "method_unavailable",
            f"A job that uses Jev takes at most {max_rows:,} rows; this one has {n_rows:,}.",
        )


def single_input(request: SingleJobRequest, job_id: str) -> SingleInput:
    """The one-row CSV of a single entry, with a mapping that sends each column to its own name."""
    values = {"id": request.entry.id, **request.entry.model_dump(exclude={"id"})}
    if values["id"] is None:
        values["id"] = f"entry-{job_id[:8]}"
    cleaned = {name: (value or "").strip() for name, value in values.items()}
    if not cleaned["name"]:
        raise JobRefusal(
            422,
            "request_invalid",
            "The request is not valid.",
            [FieldError(loc=["body", "entry", "name"], msg="The company name is empty.", type="value_error")],
        )
    if not cleaned["id"]:
        raise JobRefusal(422, "id_empty", "The company ID is empty.")
    columns = [name for name in SINGLE_COLUMNS if cleaned[name] or name in ("id", "name")]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerow([cleaned[name] for name in columns])
    mappings = [ColumnMapping(source_column=name, target_column=name) for name in columns]
    return SingleInput(out.getvalue().encode(), mappings, len(columns))
