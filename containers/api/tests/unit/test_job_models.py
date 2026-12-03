import json
from pathlib import Path
from typing import get_args

import jsonschema
import pytest
from pydantic import ValidationError

from trustmerge_api.config import load_settings
from trustmerge_api.jobs import models
from trustmerge_api.jobs.models import (
    ApiError,
    JobSpec,
    JobStatus,
    SingleJobRequest,
)

SHARED = Path(__file__).resolve().parents[4] / "docs" / "shared_formats"


class TestModels:
    def test_a_job_spec_needs_two_mappings_and_a_clean_source_name(self):
        ok = {"source_name": "acme_corp", "mappings": [{"source_column": "a", "target_column": "id"}] * 2}
        assert JobSpec.model_validate(ok).fusion_method == "tuned"
        for bad in (
            {**ok, "mappings": ok["mappings"][:1]},
            {**ok, "source_name": "Acme"},
            {**ok, "source_name": "a__b"},
            {**ok, "source_name": "a" * 41},
            {**ok, "extra": 1},
            {**ok, "mappings": [{"source_column": "a", "target_column": "color"}] * 2},
            {**ok, "fusion_method": "naive"},
        ):
            with pytest.raises(ValidationError):
                JobSpec.model_validate(bad)

    def test_a_single_request_defaults(self):
        request = SingleJobRequest.model_validate({"entry": {"name": "Acme"}})
        assert (request.source_name, request.matching_method, request.fusion_method) == (
            "single_entry",
            "splink",
            "tuned",
        )
        assert request.entry.id is None

    def test_a_job_status_needs_a_16_hex_job_id(self):
        fields = {
            "input_kind": "batch",
            "source_name": "acme",
            "filename": "a.csv",
            "n_rows": 1,
            "matching_method": "splink",
            "fusion_method": "tuned",
            "state": "queued",
            "stage": "queued",
            "chunks": {"total": 0, "queued": 0, "running": 0, "succeeded": 0, "failed": 0, "skipped": 0},
            "created_at": "2026-11-30T00:00:00Z",
            "started_at": None,
            "finished_at": None,
            "run_id": None,
            "retry_of": None,
            "error": None,
        }
        assert JobStatus.model_validate({**fields, "job_id": "0123456789abcdef"})
        for bad in ("0123456789ABCDEF", "0123456789abcde", "0123456789abcdeg"):
            with pytest.raises(ValidationError):
                JobStatus.model_validate({**fields, "job_id": bad})

    def test_an_api_error_code_must_be_in_the_table(self):
        assert ApiError(code="jobs_disabled", message="off")
        with pytest.raises(ValidationError):
            ApiError(code="made_up", message="x")


class TestSettings:
    JOB_VARS = (
        "TM_JOBS_ENABLED",
        "TM_REDIS_URL",
        "TM_JOBS_DIR",
        "TM_APP_RUNS_DIR",
        "TM_MAX_ROWS",
        "TM_MAX_COLUMNS",
        "TM_JEV_MAX_ROWS",
        "TM_BASELINE_SOURCES",
    )

    @pytest.fixture(autouse=True)
    def clean_env(self, monkeypatch):
        for name in self.JOB_VARS:
            monkeypatch.delenv(name, raising=False)

    def test_defaults_keep_jobs_off(self):
        s = load_settings()
        assert s.jobs_enabled is False
        assert s.redis_url == "redis://localhost:6379/0"
        assert (str(s.jobs_dir), str(s.app_runs_dir)) == ("/data/jobs", "/data/app_runs")
        assert (s.max_rows, s.max_columns, s.jev_max_rows) == (20_000, 50, 2_000)
        assert s.baseline_sources == ("forbes", "dbpedia", "fullcontact")

    def test_are_read_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("TM_JOBS_ENABLED", "true")
        monkeypatch.setenv("TM_REDIS_URL", "redis://redis:6379/0")
        monkeypatch.setenv("TM_JOBS_DIR", "/tmp/jobs")
        monkeypatch.setenv("TM_APP_RUNS_DIR", "/tmp/app_runs")
        monkeypatch.setenv("TM_MAX_ROWS", "500")
        monkeypatch.setenv("TM_MAX_COLUMNS", "9")
        monkeypatch.setenv("TM_JEV_MAX_ROWS", "300")
        monkeypatch.setenv("TM_BASELINE_SOURCES", " a, b ,,c")
        s = load_settings()
        assert s.jobs_enabled is True
        assert s.redis_url == "redis://redis:6379/0"
        assert (str(s.jobs_dir), str(s.app_runs_dir)) == ("/tmp/jobs", "/tmp/app_runs")
        assert (s.max_rows, s.max_columns, s.jev_max_rows) == (500, 9, 300)
        assert s.baseline_sources == ("a", "b", "c")

    @pytest.mark.parametrize("name", ["TM_MAX_ROWS", "TM_MAX_COLUMNS", "TM_JEV_MAX_ROWS"])
    @pytest.mark.parametrize("value", ["0", "-1", "ten", "1.5"])
    def test_a_limit_must_be_a_positive_whole_number(self, monkeypatch, name, value):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=name):
            load_settings()

    def test_an_empty_redis_url_means_the_default(self, monkeypatch):
        monkeypatch.setenv("TM_REDIS_URL", " ")
        assert load_settings().redis_url == "redis://localhost:6379/0"

    def test_the_redis_url_stays_out_of_the_repr(self, monkeypatch):
        monkeypatch.setenv("TM_REDIS_URL", "redis://:s3cret-pass@redis:6379/0")
        assert "s3cret-pass" not in repr(load_settings())


def load_format(name: str) -> tuple[dict, dict]:
    schema = json.loads((SHARED / f"{name}.schema.json").read_text())
    example = json.loads((SHARED / "examples" / f"{name}.json").read_text())
    return schema, example


class TestSharedFormats:
    """docs/shared_formats/job_*.schema.json: the worker's tests check the same files."""

    @pytest.mark.parametrize("name", ["job_spec", "job_record", "job_chunk"])
    def test_the_example_matches_its_schema(self, name):
        schema, example = load_format(name)
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(example, schema, format_checker=jsonschema.FormatChecker())

    def test_the_spec_example_is_a_valid_job_spec(self):
        _, example = load_format("job_spec")
        spec = {k: example[k] for k in ("source_name", "mappings", "matching_method", "fusion_method")}
        assert JobSpec.model_validate(spec)

    def test_the_schema_values_are_the_models_values(self):
        record, _ = load_format("job_record")
        props = record["properties"]
        assert set(props["state"]["enum"]) == set(get_args(models.JobState))
        assert set(props["stage"]["enum"]) == set(get_args(models.JobStage))
        assert set(props["error_code"]["enum"]) == set(get_args(models.WorkerErrorCode))
        assert set(props["input_kind"]["enum"]) == set(get_args(models.InputKind))
        assert set(props["matching_method"]["enum"]) == set(get_args(models.MatchingMethod))
        assert set(props["fusion_method"]["enum"]) == set(get_args(models.FusionMethod))
        chunk, _ = load_format("job_chunk")
        assert set(chunk["properties"]["state"]["enum"]) == set(get_args(models.ChunkState))
        assert set(chunk["properties"]["error_code"]["enum"]) == {None, *get_args(models.WorkerErrorCode)}
        spec, _ = load_format("job_spec")
        targets = spec["properties"]["mappings"]["items"]["properties"]["target_column"]["enum"]
        assert set(targets) == set(get_args(models.TargetColumn))

    def test_the_schemas_use_the_models_patterns(self):
        spec, _ = load_format("job_spec")
        record, _ = load_format("job_record")
        assert spec["properties"]["job_id"]["pattern"] == models.JOB_ID
        assert record["properties"]["job_id"]["pattern"] == models.JOB_ID
        assert spec["properties"]["source_name"]["pattern"] == models.SOURCE_NAME
        assert record["properties"]["idempotency_key"]["pattern"] == models.IDEMPOTENCY_KEY

    @pytest.mark.parametrize(
        ("name", "change"),
        [
            ("job_spec", {"job_id": "NOT-A-JOB-ID"}),
            ("job_spec", {"mappings": []}),
            ("job_spec", {"surprise": 1}),
            ("job_record", {"state": "paused"}),
            ("job_record", {"n_rows": 30}),
            ("job_record", {"created_at": "2026-11-30 14:05:09"}),
            ("job_chunk", {"state": "done"}),
            ("job_chunk", {"rows": "30"}),
        ],
    )
    def test_the_schemas_refuse_bad_values(self, name, change):
        schema, example = load_format(name)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({**example, **change}, schema)
