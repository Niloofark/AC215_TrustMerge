"""docs/shared_formats/job_*.schema.json: the schemas accept their examples and refuse bad values."""

import json
from pathlib import Path

import jsonschema
import pytest

SHARED = Path(__file__).resolve().parents[3] / "docs" / "shared_formats"
FORMATS = ["job_spec", "job_record", "job_chunk", "cloud_job", "cloud_manifest"]


def load_format(name: str) -> tuple[dict, dict]:
    # The timestamp pattern also runs when jsonschema lacks its optional RFC3339 checker.
    schema = json.loads((SHARED / f"{name}.schema.json").read_text())
    example = json.loads((SHARED / "examples" / f"{name}.json").read_text())
    return schema, example


@pytest.mark.parametrize("name", FORMATS)
def test_the_example_matches_its_schema(name):
    schema, example = load_format(name)
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(example, schema, format_checker=jsonschema.FormatChecker())


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("cloud_job", {"state": "failed"}),
        ("cloud_job", {"errorCode": "unknown"}),
        ("cloud_job", {"errorCode": "worker_lost"}),
        ("cloud_job", {"createdAt": "yesterday"}),
        ("cloud_manifest", {"files": {}}),
        ("job_spec", {"job_id": "NOT-A-JOB-ID"}),
        ("job_spec", {"mappings": []}),
        ("job_spec", {"surprise": 1}),
        ("job_record", {"state": "paused"}),
        ("job_record", {"n_rows": 30}),
        ("job_record", {"error_code": "exploded"}),
        ("job_record", {"created_at": "2026-11-30 14:05:09"}),
        ("job_chunk", {"state": "done"}),
        ("job_chunk", {"rows": "30"}),
    ],
)
def test_the_schemas_refuse_bad_values(name, change):
    schema, example = load_format(name)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**example, **change}, schema, format_checker=jsonschema.FormatChecker())


def test_a_record_needs_its_required_fields():
    schema, example = load_format("job_record")
    for field in schema["required"]:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({k: v for k, v in example.items() if k != field}, schema)


def test_a_failed_record_with_an_error_is_valid():
    schema, example = load_format("job_record")
    failed = {
        **example,
        "state": "failed",
        "error_code": "worker_lost",
        "error_message": "The worker stopped while it ran this job.",
        "finished_at": "2026-11-30T14:09:00Z",
    }
    jsonschema.validate(failed, schema)
