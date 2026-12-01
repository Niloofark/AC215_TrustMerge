"""The job contract: OpenAPI lists the six routes, and the models, settings and shared formats hold."""

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import get_args

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from rq import Worker

from conftest import free_port
from trustmerge_api.config import Settings, load_settings
from trustmerge_api.extract.models import ExtractRequest, ExtractResponse
from trustmerge_api.jobs import models
from trustmerge_api.jobs.models import (
    ApiError,
    Capabilities,
    ErrorResponse,
    JobSpec,
    JobStatus,
    SingleJobRequest,
)
from trustmerge_api.main import MAX_UPLOAD_BYTES, create_app

SHARED = Path(__file__).resolve().parents[3] / "docs" / "shared_formats"
KEY = "k3y-for-tests-0123456789abcdef"
SPEC = (
    '{"source_name": "acme", "mappings": [{"source_column": "Id", "target_column": "id"}, '
    '{"source_column": "Name", "target_column": "name"}]}'
)
CSV = ("upload.csv", b"Id,Name\n1,Acme\n", "text/csv")
HEADERS = {"Idempotency-Key": "key-0123456789"}


# (method, path, success status, error statuses documented for it): the table in the plan's "HTTP routes".
ROUTES = [
    ("post", "/api/jobs/batch", "201", {"400", "409", "413", "422", "503"}),
    ("post", "/api/jobs/single", "201", {"400", "409", "422", "503"}),
    ("get", "/api/jobs", "200", {"422", "503"}),
    ("get", "/api/jobs/{job_id}", "200", {"404", "422", "503"}),
    ("post", "/api/jobs/{job_id}/retry", "201", {"400", "404", "409", "422", "503"}),
    ("get", "/api/capabilities", "200", set()),
]


def call_each_job_route(client: TestClient) -> dict[str, object]:
    """One valid request per job route, keyed by 'METHOD path'."""
    single = {"entry": {"name": "Acme"}}
    return {
        "POST /api/jobs/batch": client.post(
            "/api/jobs/batch", files={"file": CSV}, data={"spec": SPEC}, headers=HEADERS
        ),
        "POST /api/jobs/single": client.post("/api/jobs/single", json=single, headers=HEADERS),
        "GET /api/jobs": client.get("/api/jobs"),
        "GET /api/jobs/{job_id}": client.get("/api/jobs/0123456789abcdef"),
        "POST /api/jobs/{job_id}/retry": client.post("/api/jobs/0123456789abcdef/retry", headers=HEADERS),
    }


@pytest.fixture
def jobs_off(settings: Settings) -> TestClient:
    return TestClient(create_app(replace(settings, jobs_enabled=False)))


@pytest.fixture
def jobs_on(settings: Settings) -> TestClient:
    return TestClient(create_app(replace(settings, jobs_enabled=True)))


def ref(schema: dict) -> str:
    return schema["$ref"].rsplit("/", 1)[-1]


class TestOpenApi:
    @pytest.fixture
    def spec(self, client: TestClient) -> dict:
        return client.get("/openapi.json").json()

    def test_lists_the_six_routes(self, spec):
        found = {(m, p) for p, item in spec["paths"].items() for m in item if "job" in p or "capab" in p}
        assert found == {(m, p) for m, p, _, _ in ROUTES}

    @pytest.mark.parametrize(("method", "path", "ok", "errors"), ROUTES)
    def test_documents_the_status_codes(self, spec, method, path, ok, errors):
        responses = spec["paths"][path][method]["responses"]
        assert set(responses) >= {ok, *errors}
        for status in errors:
            assert ref(responses[status]["content"]["application/json"]["schema"]) == "ErrorResponse"

    @pytest.mark.parametrize(
        ("method", "path", "model"),
        [
            ("post", "/api/jobs/batch", "JobStatus"),
            ("post", "/api/jobs/single", "JobStatus"),
            ("get", "/api/jobs", "JobPage"),
            ("get", "/api/jobs/{job_id}", "JobStatus"),
            ("post", "/api/jobs/{job_id}/retry", "JobStatus"),
            ("get", "/api/capabilities", "Capabilities"),
        ],
    )
    def test_documents_the_success_model(self, spec, method, path, model):
        responses = spec["paths"][path][method]["responses"]
        success = "201" if "201" in responses else "200"
        assert ref(responses[success]["content"]["application/json"]["schema"]) == model

    def test_a_replay_is_documented_as_200_job_status(self, spec):
        for path in ("/api/jobs/batch", "/api/jobs/single", "/api/jobs/{job_id}/retry"):
            replay = spec["paths"][path]["post"]["responses"]["200"]
            assert ref(replay["content"]["application/json"]["schema"]) == "JobStatus"

    def test_the_post_routes_take_the_idempotency_key_header(self, spec):
        for path in ("/api/jobs/batch", "/api/jobs/single", "/api/jobs/{job_id}/retry"):
            params = spec["paths"][path]["post"]["parameters"]
            assert [p["name"] for p in params if p["in"] == "header"] == ["Idempotency-Key"]

    def test_the_batch_route_takes_a_file_and_a_spec_part(self, spec):
        body = spec["paths"]["/api/jobs/batch"]["post"]["requestBody"]["content"]["multipart/form-data"]
        schema = spec["components"]["schemas"][ref(body["schema"])]
        assert set(schema["required"]) == {"file", "spec"}
        assert schema["properties"]["file"]["contentMediaType"] == "application/octet-stream"

    def test_the_single_route_takes_a_single_job_request(self, spec):
        body = spec["paths"]["/api/jobs/single"]["post"]["requestBody"]["content"]["application/json"]
        assert ref(body["schema"]) == "SingleJobRequest"

    def test_the_job_id_path_parameter_has_the_job_id_pattern(self, spec):
        for method, path in (("get", "/api/jobs/{job_id}"), ("post", "/api/jobs/{job_id}/retry")):
            params = {p["name"]: p for p in spec["paths"][path][method]["parameters"]}
            assert params["job_id"]["schema"]["pattern"] == models.JOB_ID

    def test_the_list_route_has_the_paging_and_state_query(self, spec):
        params = {p["name"]: p for p in spec["paths"]["/api/jobs"]["get"]["parameters"]}
        assert set(params) == {"limit", "offset", "state"}
        limit = params["limit"]["schema"]
        assert (limit["default"], limit["minimum"], limit["maximum"]) == (20, 1, 100)
        assert params["offset"]["schema"]["minimum"] == 0
        assert not params["state"].get("required")

    def test_job_routes_name_the_api_key(self, spec):
        for _, path, _, _ in ROUTES:
            for operation in spec["paths"][path].values():
                assert operation["security"], path

    def test_does_not_depend_on_the_settings(self, jobs_on, jobs_off):
        assert jobs_on.app.openapi() == jobs_off.app.openapi()

    def test_documents_extract_and_entity_contracts(self, spec):
        extract = spec["paths"]["/api/extract"]["post"]
        assert ref(extract["requestBody"]["content"]["application/json"]["schema"]) == "ExtractRequest"
        assert ref(extract["responses"]["200"]["content"]["application/json"]["schema"]) == "ExtractResponse"
        assert set(extract["responses"]) >= {"200", "413", "422", "429", "502", "503"}
        entity = spec["paths"]["/api/runs/{run_id}/entity"]["get"]
        assert ref(entity["responses"]["200"]["content"]["application/json"]["schema"]) == "EntityDetail"
        assert {p["name"] for p in entity["parameters"]} == {"run_id", "record_id", "threshold"}


class TestExtractContract:
    def test_models_and_errors_are_frozen(self):
        assert ExtractRequest.model_fields["text"].annotation is str
        assert ExtractResponse.model_fields["suggested_id"].annotation is str
        expected = {
            "text_too_long",
            "extract_disabled",
            "extract_unavailable",
            "extract_rate_limited",
            "extract_failed",
        }
        assert expected <= set(models.ApiErrorCode.__args__)

    def test_capabilities_include_extract(self, settings):
        caps = TestCapabilities().caps(settings)
        assert caps.extract.model is None
        assert caps.extract.max_chars == 20_000
        assert caps.extract.reason == "Reading pasted text is turned off on this server."


class TestJobsOff:
    def test_every_job_route_but_capabilities_answers_503_jobs_disabled(self, jobs_off):
        for name, reply in call_each_job_route(jobs_off).items():
            assert reply.status_code == 503, name
            body = reply.json()
            assert body["detail"]["code"] == "jobs_disabled", name
            assert ErrorResponse.model_validate(body)

    def test_a_missing_key_is_503_before_it_is_400(self, jobs_off):
        assert jobs_off.post("/api/jobs/single", json={"entry": {"name": "A"}}).status_code == 503


class TestKeyCheckWhenJobsAreOn:
    @pytest.mark.parametrize("key", [None, "short", "has spaces in it", "x" * 129, "ok-but-bad-char-!"])
    def test_a_missing_or_malformed_key_is_400_on_the_three_post_routes(self, jobs_on, key):
        headers = {"Idempotency-Key": key} if key else {}
        replies = [
            jobs_on.post("/api/jobs/batch", files={"file": CSV}, data={"spec": SPEC}, headers=headers),
            jobs_on.post("/api/jobs/single", json={"entry": {"name": "A"}}, headers=headers),
            jobs_on.post("/api/jobs/0123456789abcdef/retry", headers=headers),
        ]
        for reply in replies:
            assert reply.status_code == 400
            assert ErrorResponse.model_validate(reply.json()).detail.code == "idempotency_key_required"

    def test_the_get_routes_need_no_key(self, settings, redis, redis_url):
        client = TestClient(create_app(replace(settings, jobs_enabled=True, redis_url=redis_url)))
        assert client.get("/api/jobs").json() == {"items": [], "total": 0}
        missing = client.get("/api/jobs/0123456789abcdef")
        assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "job_not_found")


class TestCapabilities:
    OFF = "Background jobs are turned off on this server."

    def caps(self, settings: Settings, **changes) -> Capabilities:
        client = TestClient(create_app(replace(settings, **changes)))
        reply = client.get("/api/capabilities")
        assert reply.status_code == 200
        return Capabilities.model_validate(reply.json())

    def test_when_jobs_are_off_nothing_is_available_and_redis_is_not_asked(self, settings):
        caps = self.caps(settings, jobs_enabled=False, redis_url=f"redis://127.0.0.1:{free_port()}/0")
        assert (caps.jobs_enabled, caps.queue_reachable, caps.workers, caps.jobs_available) == (
            False,
            False,
            0,
            False,
        )
        assert caps.chunk_rows is None
        for method in (caps.matching.splink, caps.matching.jev, caps.fusion.tuned, caps.fusion.calibrated):
            assert (method.available, method.reason) == (False, self.OFF)

    def test_the_limits_are_always_stated(self, settings):
        caps = self.caps(settings, jobs_enabled=False)
        assert (caps.max_upload_bytes, caps.max_rows, caps.max_columns) == (26_214_400, 20_000, 50)
        assert caps.jev_max_rows == 2_000
        assert self.caps(settings, jev_max_rows=300).jev_max_rows == 300
        assert caps.max_upload_bytes == MAX_UPLOAD_BYTES
        assert self.caps(settings, max_rows=500, max_columns=7).max_rows == 500

    def test_an_unreachable_queue_is_reported_within_a_few_seconds(self, settings):
        started = time.monotonic()
        caps = self.caps(settings, jobs_enabled=True, redis_url=f"redis://127.0.0.1:{free_port()}/0")
        assert time.monotonic() - started < 5
        assert (caps.queue_reachable, caps.workers, caps.jobs_available) == (False, 0, False)
        assert caps.matching.splink.reason == "The job queue is not reachable."

    def test_a_queue_with_no_worker_is_not_available(self, settings, redis, redis_url):
        caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        assert (caps.queue_reachable, caps.workers, caps.jobs_available) == (True, 0, False)
        assert caps.fusion.tuned.reason == "No worker is running."
        assert caps.chunk_rows is None

    def test_a_live_worker_makes_jobs_available_and_its_report_sets_the_methods(
        self, settings, redis, redis_url
    ):
        redis.set(
            "tm:capabilities",
            json.dumps(
                {
                    "jev": {"available": False, "reason": "Jev is turned off."},
                    "jev_matching": {"available": False, "reason": "Jev is turned off."},
                    "calibrated": {"available": True, "reason": None},
                    "chunk_rows": 2000,
                    "worker_version": "0.1.0",
                    "written_at": "2026-11-30T14:00:00Z",
                }
            ),
        )
        worker = Worker(["tm-high"], connection=redis, name="test-worker")
        worker.register_birth()
        try:
            caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        finally:
            worker.register_death()
        assert (caps.queue_reachable, caps.workers, caps.jobs_available) == (True, 1, True)
        assert caps.chunk_rows == 2000
        assert caps.matching.splink.available and caps.fusion.tuned.available
        assert caps.fusion.calibrated.available
        assert (caps.matching.jev.available, caps.matching.jev.reason) == (False, "Jev is turned off.")
        assert (caps.fusion.jev.available, caps.fusion.jev.reason) == (False, "Jev is turned off.")

    @pytest.mark.parametrize(
        ("jev", "jev_matching"),
        [(True, False), (False, True)],
        ids=["matcher-missing-fusion-on", "fusion-off-matching-on"],
    )
    def test_jev_matching_and_jev_fusion_each_read_their_own_entry(
        self, settings, redis, redis_url, jev, jev_matching
    ):
        redis.set(
            "tm:capabilities",
            json.dumps(
                {
                    "jev": {"available": jev, "reason": None if jev else "fusion off"},
                    "jev_matching": {
                        "available": jev_matching,
                        "reason": None if jev_matching else "matcher off",
                    },
                }
            ),
        )
        worker = Worker(["tm-high"], connection=redis, name="test-worker")
        worker.register_birth()
        try:
            caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        finally:
            worker.register_death()
        assert caps.fusion.jev.available is jev
        assert caps.matching.jev.available is jev_matching
        assert caps.fusion.jev.reason == (None if jev else "fusion off")
        assert caps.matching.jev.reason == (None if jev_matching else "matcher off")

    def test_a_worker_that_reports_only_jev_has_no_jev_matching(self, settings, redis, redis_url):
        redis.set("tm:capabilities", json.dumps({"jev": {"available": True, "reason": None}}))
        worker = Worker(["tm-high"], connection=redis, name="test-worker")
        worker.register_birth()
        try:
            caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        finally:
            worker.register_death()
        assert caps.fusion.jev.available is True
        assert caps.matching.jev.available is False

    def test_a_method_the_worker_did_not_report_is_unavailable(self, settings, redis, redis_url):
        worker = Worker(["tm-high"], connection=redis, name="test-worker")
        worker.register_birth()
        try:
            caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        finally:
            worker.register_death()
        assert caps.jobs_available
        assert caps.matching.splink.available
        assert not caps.matching.jev.available and not caps.fusion.calibrated.available

    @pytest.mark.parametrize(
        "junk", ["not json", "[1, 2]", '{"chunk_rows": "many", "jev": 3, "jev_matching": 3}']
    )
    def test_a_garbled_worker_report_is_ignored(self, settings, redis, redis_url, junk):
        redis.set("tm:capabilities", junk)
        caps = self.caps(settings, jobs_enabled=True, redis_url=redis_url)
        assert caps.chunk_rows is None
        assert not caps.matching.jev.available


class TestRequestInvalid:
    """A request of the wrong shape is 422 `request_invalid` first, whatever the settings say."""

    @pytest.fixture(params=[False, True], ids=["jobs-off", "jobs-on"])
    def client_either(self, request, jobs_off, jobs_on) -> TestClient:
        return jobs_on if request.param else jobs_off

    @pytest.mark.parametrize(
        ("name", "send", "field"),
        [
            ("no entry", lambda c: c.post("/api/jobs/single", json={}, headers=HEADERS), ["body", "entry"]),
            (
                "an empty name",
                lambda c: c.post("/api/jobs/single", json={"entry": {"name": ""}}, headers=HEADERS),
                ["body", "entry", "name"],
            ),
            (
                "an unknown field",
                lambda c: c.post(
                    "/api/jobs/single", json={"entry": {"name": "A", "bogus": 1}}, headers=HEADERS
                ),
                ["body", "entry", "bogus"],
            ),
            ("limit 0", lambda c: c.get("/api/jobs", params={"limit": 0}), ["query", "limit"]),
            ("limit 101", lambda c: c.get("/api/jobs", params={"limit": 101}), ["query", "limit"]),
            ("offset -1", lambda c: c.get("/api/jobs", params={"offset": -1}), ["query", "offset"]),
            ("a bad state", lambda c: c.get("/api/jobs", params={"state": "bogus"}), ["query", "state"]),
            (
                "no file",
                lambda c: c.post("/api/jobs/batch", data={"spec": SPEC}, headers=HEADERS),
                ["body", "file"],
            ),
            (
                "no spec",
                lambda c: c.post("/api/jobs/batch", files={"file": CSV}, headers=HEADERS),
                ["body", "spec"],
            ),
        ],
    )
    def test_answers_422_request_invalid_with_the_field(self, client_either, name, send, field):
        reply = send(client_either)
        assert reply.status_code == 422, name
        detail = reply.json()["detail"]
        assert detail["code"] == "request_invalid"
        assert field in [e["loc"] for e in detail["errors"]], name
        assert all(set(e) == {"loc", "msg", "type"} for e in detail["errors"])
        assert ErrorResponse.model_validate(reply.json())

    @pytest.mark.parametrize(
        "job_id",
        ["nope", "0123456789ABCDEF", "0123456789abcde", "0123456789abcdef0", "0123456789abcdeg"],
    )
    def test_a_job_id_that_is_not_16_lowercase_hex_digits_is_422(self, client_either, job_id):
        replies = [
            client_either.get(f"/api/jobs/{job_id}"),
            client_either.post(f"/api/jobs/{job_id}/retry", headers=HEADERS),
        ]
        for reply in replies:
            assert reply.status_code == 422
            detail = reply.json()["detail"]
            assert detail["code"] == "request_invalid"
            assert ["path", "job_id"] in [e["loc"] for e in detail["errors"]]

    def test_the_answer_does_not_repeat_what_was_sent(self, jobs_off):
        secret = "do-not-echo-this-value"
        reply = jobs_off.post("/api/jobs/single", json={"entry": {"name": secret, "bogus": secret}})
        assert reply.status_code == 422
        assert secret not in reply.text

    def test_other_routes_keep_the_default_shape(self, client):
        reply = client.get("/api/runs/tiny/cells", params={"limit": 0})
        assert reply.status_code == 422
        assert isinstance(reply.json()["detail"], list)
        assert reply.json()["detail"][0]["loc"] == ["query", "limit"]


class TestApiKey:
    def test_job_routes_and_capabilities_need_the_key(self, settings, redis, redis_url):
        client = TestClient(
            create_app(replace(settings, api_key=KEY, jobs_enabled=True, redis_url=redis_url))
        )
        for name, reply in call_each_job_route(client).items():
            assert reply.status_code == 401, name
        assert client.get("/api/capabilities").status_code == 401
        assert client.get("/api/capabilities", headers={"X-API-Key": KEY}).status_code == 200
        assert client.get("/api/jobs/0123456789abcdef", headers={"X-API-Key": KEY}).status_code == 404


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
