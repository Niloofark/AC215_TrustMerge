"""The job routes on a real Redis: every `detail.code` with its status, the check order, the happy paths."""

import csv
import io
import json
import re
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import jsonschema
import pytest
from fastapi.testclient import TestClient
from redis import Redis
from rq.job import Job
from rq.serializers import JSONSerializer

from conftest import (
    MAPPINGS,
    SHARED,
    WORKER_REPORT,
    code_of,
    free_port,
    hash_of,
    make_csv,
    make_spec,
    post_batch,
    post_single,
    queued,
)
from trustmerge_api.config import MAX_UPLOAD_BYTES, Settings
from trustmerge_api.jobs import validate
from trustmerge_api.jobs.models import JOB_ID, JobPage, JobStatus
from trustmerge_api.jobs.validate import JobRefusal, check_mappings, parse_spec
from trustmerge_api.main import create_app

KEY = "key-0123456789"
HEX16 = re.compile(JOB_ID)


def schema(name: str) -> dict:
    return json.loads((SHARED / f"{name}.schema.json").read_text())


def report_without(key: str) -> dict:
    return {k: v for k, v in WORKER_REPORT.items() if k != key}


class TestCreateBatch:
    def test_accepts_the_csv_and_queues_prepare(self, jobs_client, jobs_settings, redis):
        reply = post_batch(jobs_client)
        assert reply.status_code == 201
        job = JobStatus.model_validate(reply.json())
        assert HEX16.fullmatch(job.job_id)
        assert (job.input_kind, job.source_name, job.filename, job.n_rows) == (
            "batch",
            "acme_list",
            "acme.csv",
            3,
        )
        assert (job.matching_method, job.fusion_method) == ("splink", "tuned")
        assert (job.state, job.stage) == ("queued", "queued")
        assert job.chunks.total == 0 and job.chunks.queued == 0
        assert (job.run_id, job.retry_of, job.error, job.started_at, job.finished_at) == (None,) * 5
        assert reply.json()["created_at"].endswith("Z")

    def test_the_job_record_is_what_the_worker_reads(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        record = hash_of(redis, job_id)
        jsonschema.validate(record, schema("job_record"), format_checker=jsonschema.FormatChecker())
        assert record["state"] == "queued" and record["stage"] == "queued"
        assert record["idempotency_key"] == KEY and record["n_rows"] == "3"
        assert "chunks_total" not in record and "retry_of" not in record
        assert redis.zscore("tm:jobs", job_id) is not None
        assert json.loads(redis.get(f"tm:idem:{KEY}"))["job_id"] == job_id

    def test_the_job_folder_holds_the_spec_and_the_upload_as_received(self, jobs_client, jobs_settings):
        data = make_csv(5)
        job_id = post_batch(jobs_client, data=data).json()["job_id"]
        folder = jobs_settings.jobs_dir / job_id
        assert (folder / "input" / "upload.csv").read_bytes() == data
        spec = json.loads((folder / "spec.json").read_text())
        jsonschema.validate(spec, schema("job_spec"), format_checker=jsonschema.FormatChecker())
        assert (spec["job_id"], spec["input_kind"], spec["filename"]) == (job_id, "batch", "acme.csv")
        assert (spec["n_rows"], spec["n_columns"], spec["retry_of"]) == (5, 3, None)
        assert spec["mappings"] == MAPPINGS
        assert [p.name for p in jobs_settings.jobs_dir.iterdir()] == [job_id]  # no temporary folder left

    def test_prepare_is_enqueued_with_the_exact_call(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        assert queued(redis) == [f"{job_id}-prepare"]
        assert queued(redis, "tm-default") == []
        rq_job = Job.fetch(f"{job_id}-prepare", connection=redis, serializer=JSONSerializer)
        assert rq_job.func_name == "tm_worker.tasks.prepare"
        assert list(rq_job.args) == [job_id] and rq_job.kwargs == {}
        assert (rq_job.origin, rq_job.timeout) == ("tm-high", 1200)
        assert (rq_job.result_ttl, rq_job.failure_ttl) == (86400, 604800)
        assert "enqueued_at" in hash_of(redis, job_id)

    def test_redis_holds_only_json_for_the_queued_job(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        raw = redis.hget(f"rq:job:{job_id}-prepare", "data")
        data = json.loads(zlib.decompress(raw))  # RQ compresses the payload; a pickle would not parse as JSON
        assert (data[0], data[2]) == (
            "tm_worker.tasks.prepare",
            [job_id],
        )  # RQ's (func, instance, args, kwargs)

    def test_the_same_request_again_returns_the_first_job(self, jobs_client, redis):
        first = post_batch(jobs_client)
        again = post_batch(jobs_client)
        assert (first.status_code, again.status_code) == (201, 200)
        assert first.json()["job_id"] == again.json()["job_id"]
        assert redis.zcard("tm:jobs") == 1
        assert len(queued(redis)) == 1

    def test_a_new_key_with_the_same_file_starts_another_job(self, jobs_client, redis):
        ids = {post_batch(jobs_client, key=f"key-{n}-0123456789").json()["job_id"] for n in range(2)}
        assert len(ids) == 2 and redis.zcard("tm:jobs") == 2

    def test_a_different_file_or_spec_with_the_same_key_is_409(self, jobs_client):
        assert post_batch(jobs_client).status_code == 201
        assert code_of(post_batch(jobs_client, data=make_csv(4))) == (409, "idempotency_conflict")
        assert code_of(post_batch(jobs_client, spec=make_spec(source_name="other"))) == (
            409,
            "idempotency_conflict",
        )

    def test_the_file_name_is_a_plain_name(self, jobs_client):
        reply = post_batch(jobs_client, filename="..\\..\\etc\\evil.csv")
        assert reply.json()["filename"] == "evil.csv"

    def test_methods_other_than_the_default_are_kept(self, jobs_client, redis):
        spec = make_spec(matching_method="jev", fusion_method="jev")
        job = post_batch(jobs_client, spec=spec).json()
        assert (job["matching_method"], job["fusion_method"]) == ("jev", "jev")
        assert hash_of(redis, job["job_id"])["matching_method"] == "jev"

    def test_the_job_can_be_read_back(self, jobs_client):
        job = post_batch(jobs_client).json()
        again = jobs_client.get(f"/api/jobs/{job['job_id']}")
        assert again.status_code == 200 and again.json() == job


class TestCreateSingle:
    def test_makes_a_one_row_csv_and_a_self_mapping(self, jobs_client, jobs_settings, redis):
        body = {
            "entry": {"name": "Acme Corp", "country": "Canada", "founded": "1999"},
            "source_name": "my_entry",
        }
        reply = post_single(jobs_client, body)
        assert reply.status_code == 201
        job = JobStatus.model_validate(reply.json())
        assert (job.input_kind, job.source_name, job.filename, job.n_rows) == ("single", "my_entry", None, 1)
        folder = jobs_settings.jobs_dir / job.job_id
        rows = list(csv.reader(io.StringIO((folder / "input" / "upload.csv").read_text())))
        assert rows == [
            ["id", "name", "founded", "country"],
            [f"entry-{job.job_id[:8]}", "Acme Corp", "1999", "Canada"],
        ]
        spec = json.loads((folder / "spec.json").read_text())
        jsonschema.validate(spec, schema("job_spec"), format_checker=jsonschema.FormatChecker())
        assert spec["mappings"] == [{"source_column": c, "target_column": c} for c in rows[0]]
        assert (spec["filename"], spec["n_rows"], spec["n_columns"]) == (None, 1, 4)
        assert "filename" not in hash_of(redis, job.job_id)
        assert queued(redis) == [f"{job.job_id}-prepare"]

    def test_the_default_source_name_and_a_given_id(self, jobs_client, jobs_settings):
        job = post_single(jobs_client, {"entry": {"id": "abc-1", "name": "Acme"}}).json()
        assert job["source_name"] == "single_entry"
        text = (jobs_settings.jobs_dir / job["job_id"] / "input" / "upload.csv").read_text()
        assert text == "id,name\nabc-1,Acme\n"

    def test_commas_quotes_and_line_breaks_stay_inside_their_cell(self, jobs_client, jobs_settings):
        name = 'Acme, "the best"\nLtd'
        job = post_single(jobs_client, {"entry": {"name": name}}).json()
        text = (jobs_settings.jobs_dir / job["job_id"] / "input" / "upload.csv").read_text()
        assert list(csv.reader(io.StringIO(text)))[1][1] == name

    def test_a_blank_name_is_request_invalid_with_the_field(self, jobs_client):
        reply = post_single(jobs_client, {"entry": {"name": "   "}})
        assert code_of(reply) == (422, "request_invalid")
        assert ["body", "entry", "name"] in [e["loc"] for e in reply.json()["detail"]["errors"]]

    def test_a_blank_id_is_id_empty(self, jobs_client):
        assert code_of(post_single(jobs_client, {"entry": {"id": "  ", "name": "A"}})) == (422, "id_empty")

    def test_the_same_request_again_is_200_and_a_different_one_is_409(self, jobs_client, redis):
        first = post_single(jobs_client)
        again = post_single(jobs_client)
        assert (first.status_code, again.status_code) == (201, 200)
        assert first.json()["job_id"] == again.json()["job_id"]
        assert len(queued(redis)) == 1
        other = post_single(jobs_client, {"entry": {"name": "Another"}})
        assert code_of(other) == (409, "idempotency_conflict")

    def test_the_source_name_and_the_methods_are_checked(self, jobs_client):
        taken = post_single(
            jobs_client, {"entry": {"name": "A"}, "source_name": "forbes"}, key="key-taken-0123"
        )
        assert code_of(taken) == (409, "source_name_taken")
        mixed = {"entry": {"name": "A"}, "matching_method": "jev", "fusion_method": "calibrated"}
        assert code_of(post_single(jobs_client, mixed, key="key-mixed-0123")) == (
            422,
            "method_combination_unsupported",
        )


class TestRefusals:
    """Every `detail.code` of the job routes, with its status."""

    def test_jobs_disabled(self, jobs_settings):
        client = TestClient(create_app(replace(jobs_settings, jobs_enabled=False)))
        assert code_of(post_batch(client)) == (503, "jobs_disabled")
        assert code_of(client.get("/api/jobs")) == (503, "jobs_disabled")
        assert client.get("/api/capabilities").status_code == 200

    @pytest.mark.parametrize("key", [None, "short", "has spaces in it", "x" * 129])
    def test_idempotency_key_required(self, jobs_client, key):
        assert code_of(post_batch(jobs_client, key=key)) == (400, "idempotency_key_required")
        assert code_of(post_single(jobs_client, key=key)) == (400, "idempotency_key_required")
        retry = jobs_client.post(
            "/api/jobs/0123456789abcdef/retry", headers={"Idempotency-Key": key} if key else {}
        )
        assert code_of(retry) == (400, "idempotency_key_required")

    def test_file_too_large_at_one_byte_over_25_mb(self, jobs_client, redis):
        assert code_of(post_batch(jobs_client, data=b"x" * (MAX_UPLOAD_BYTES + 1))) == (413, "file_too_large")
        assert redis.zcard("tm:jobs") == 0

    def test_a_file_of_exactly_25_mb_is_not_too_large(self, jobs_client):
        reply = post_batch(jobs_client, data=b"x" * MAX_UPLOAD_BYTES)
        assert code_of(reply) != (413, "file_too_large")

    def test_queue_unavailable_when_redis_is_down(self, jobs_settings):
        client = TestClient(
            create_app(replace(jobs_settings, redis_url=f"redis://127.0.0.1:{free_port()}/0"))
        )
        started = time.monotonic()
        replies = [
            post_batch(client),
            post_single(client),
            client.get("/api/jobs"),
            client.get("/api/jobs/0123456789abcdef"),
        ]
        retry = client.post("/api/jobs/0123456789abcdef/retry", headers={"Idempotency-Key": KEY})
        for reply in [*replies, retry]:
            assert code_of(reply) == (503, "queue_unavailable")
        assert time.monotonic() - started < 10

    def test_the_api_starts_and_answers_health_without_redis(self, jobs_settings):
        client = TestClient(
            create_app(replace(jobs_settings, redis_url=f"redis://127.0.0.1:{free_port()}/0"))
        )
        assert client.get("/api/health").status_code == 200
        caps = client.get("/api/capabilities").json()
        assert (caps["queue_reachable"], caps["jobs_available"]) == (False, False)

    def test_idempotency_conflict_on_every_post_route(self, jobs_client, redis):
        failed = post_batch(jobs_client, key="key-first-0123456").json()["job_id"]
        redis.hset(
            f"tm:job:{failed}",
            mapping={"state": "failed", "stage": "matching", "error_code": "matching_failed"},
        )
        other = post_batch(jobs_client, key="key-second-012345").json()["job_id"]
        redis.hset(
            f"tm:job:{other}",
            mapping={"state": "failed", "stage": "matching", "error_code": "matching_failed"},
        )
        assert (
            jobs_client.post(
                f"/api/jobs/{failed}/retry", headers={"Idempotency-Key": "key-retry-012345"}
            ).status_code
            == 201
        )
        conflict = jobs_client.post(
            f"/api/jobs/{other}/retry", headers={"Idempotency-Key": "key-retry-012345"}
        )
        assert code_of(conflict) == (409, "idempotency_conflict")
        assert post_single(jobs_client, key="key-first-0123456").status_code == 409

    def test_job_not_found(self, jobs_client):
        assert code_of(jobs_client.get("/api/jobs/0123456789abcdef")) == (404, "job_not_found")
        retry = jobs_client.post("/api/jobs/0123456789abcdef/retry", headers={"Idempotency-Key": KEY})
        assert code_of(retry) == (404, "job_not_found")

    @pytest.mark.parametrize(
        ("name", "data"),
        [
            ("an unterminated quote", b'Company ID,Company Name\n1,"unclosed quote\n'),
            ("bytes that are not a table", bytes(range(256)) * 4),
        ],
    )
    def test_csv_unreadable(self, jobs_client, name, data):
        assert code_of(post_batch(jobs_client, data=data)) == (422, "csv_unreadable"), name

    @pytest.mark.parametrize("data", [b"", b"\n\n", b"Company ID,Company Name,Country\n"])
    def test_csv_empty(self, jobs_client, data):
        assert code_of(post_batch(jobs_client, data=data)) == (422, "csv_empty")

    def test_too_many_rows_at_20_001(self, jobs_client, redis):
        assert post_batch(jobs_client, data=make_csv(20_000), key="key-20000-012345").status_code == 201
        assert code_of(post_batch(jobs_client, data=make_csv(20_001))) == (413, "too_many_rows")
        assert redis.zcard("tm:jobs") == 1

    def test_too_many_columns_at_51(self, jobs_client):
        def wide(n: int) -> bytes:
            return (
                ",".join(f"c{i}" for i in range(n)) + "\n" + ",".join("v" for _ in range(n)) + "\n"
            ).encode()

        spec = make_spec(
            mappings=[
                {"source_column": "c0", "target_column": "id"},
                {"source_column": "c1", "target_column": "name"},
            ]
        )
        assert post_batch(jobs_client, data=wide(50), spec=spec, key="key-50cols-01234").status_code == 201
        assert code_of(post_batch(jobs_client, data=wide(51), spec=spec)) == (413, "too_many_columns")

    def test_csv_limits_are_applied_before_an_unbounded_dataframe_is_built(self, monkeypatch):
        calls: list[int | None] = []
        real = validate.pd.read_csv

        def tracked(*args, **kwargs):
            calls.append(kwargs.get("nrows"))
            return real(*args, **kwargs)

        monkeypatch.setattr(validate.pd, "read_csv", tracked)
        frame = validate.read_csv(make_csv(3), max_rows=20_000, max_columns=50)
        assert len(frame) == 3 and calls == [20_001]

        wide = (",".join(f"c{i}" for i in range(51)) + "\n" + ",".join("v" for _ in range(51))).encode()
        with pytest.raises(JobRefusal) as refused:
            validate.read_csv(wide, max_rows=20_000, max_columns=50)
        assert refused.value.code == "too_many_columns" and calls == [20_001]

    @pytest.mark.parametrize(
        "spec",
        [
            "not json",
            "[]",
            json.dumps({"source_name": "acme_list"}),
            make_spec(mappings=MAPPINGS[:1]),
            make_spec(source_name="Bad Name"),
            make_spec(surprise=1),
            make_spec(fusion_method="naive"),
        ],
    )
    def test_spec_invalid(self, jobs_client, spec):
        reply = post_batch(jobs_client, spec=spec)
        assert code_of(reply) == (422, "spec_invalid")
        assert "Bad Name" not in reply.json()["detail"]["message"]

    @pytest.mark.parametrize(
        ("code", "mappings"),
        [
            ("mapping_unknown_column", [*MAPPINGS[:2], {"source_column": "Nope", "target_column": "city"}]),
            (
                "mapping_duplicate_column",
                [
                    *MAPPINGS[:2],
                    {"source_column": "Country", "target_column": "city"},
                    {"source_column": "Country", "target_column": "country"},
                ],
            ),
            (
                "mapping_duplicate_target",
                [*MAPPINGS[:2], {"source_column": "Country", "target_column": "name"}],
            ),
            ("mapping_missing_id", MAPPINGS[1:]),
        ],
    )
    def test_mapping_errors(self, jobs_client, code, mappings):
        assert code_of(post_batch(jobs_client, spec=make_spec(mappings=mappings))) == (422, code)

    def test_mapping_no_attribute_is_unreachable_through_the_route_but_checked(self):
        # JobSpec wants two mappings and two targets cannot both be `id`, so only the check shows it.
        parse = parse_spec(make_spec())
        only_id = [parse.mappings[0]]
        with pytest.raises(JobRefusal) as refused:
            check_mappings(only_id, ["Company ID", "Company Name"])
        assert (refused.value.status, refused.value.code) == (422, "mapping_no_attribute")

    def test_id_empty_names_the_row(self, jobs_client):
        data = b"Company ID,Company Name,Country\n1,A,CA\n  ,B,CA\n3,C,CA\n"
        reply = post_batch(jobs_client, data=data)
        assert code_of(reply) == (422, "id_empty")
        assert "Row 2" in reply.json()["detail"]["message"]

    def test_id_duplicate_names_both_rows(self, jobs_client):
        data = b"Company ID,Company Name,Country\n1,A,CA\n2,B,CA\n1,C,CA\n"
        reply = post_batch(jobs_client, data=data)
        assert code_of(reply) == (422, "id_duplicate")
        assert "Rows 1 and 3" in reply.json()["detail"]["message"]

    def test_an_id_that_already_has_the_source_prefix_collides_with_the_bare_id(self, jobs_client):
        data = b"Company ID,Company Name,Country\n7,A,CA\nacme_list:7,B,CA\n"
        assert code_of(post_batch(jobs_client, data=data)) == (422, "id_duplicate")

    @pytest.mark.parametrize("name", ["forbes", "dbpedia", "fullcontact", "schema_mapping"])
    def test_source_name_taken(self, jobs_client, name):
        assert code_of(post_batch(jobs_client, spec=make_spec(source_name=name))) == (
            409,
            "source_name_taken",
        )

    def test_the_taken_names_follow_the_setting(self, jobs_settings, redis, worker_up):
        client = TestClient(create_app(replace(jobs_settings, baseline_sources=("acme_list",))))
        assert code_of(post_batch(client)) == (409, "source_name_taken")
        assert post_batch(client, spec=make_spec(source_name="forbes")).status_code == 201

    def test_method_combination_unsupported(self, jobs_client):
        spec = make_spec(matching_method="jev", fusion_method="calibrated")
        assert code_of(post_batch(jobs_client, spec=spec)) == (422, "method_combination_unsupported")

    @pytest.mark.parametrize(
        ("report", "spec"),
        [
            (report_without("jev"), {"fusion_method": "jev"}),
            (report_without("jev_matching"), {"matching_method": "jev"}),
            (report_without("calibrated"), {"fusion_method": "calibrated"}),
            (
                {**WORKER_REPORT, "jev": {"available": False, "reason": "Jev is turned off on the worker."}},
                {"fusion_method": "jev"},
            ),
        ],
    )
    def test_method_unavailable_when_the_worker_does_not_offer_it(self, jobs_client, redis, report, spec):
        redis.set("tm:capabilities", json.dumps(report))
        reply = post_batch(jobs_client, spec=make_spec(**spec))
        assert code_of(reply) == (503, "method_unavailable")
        assert redis.zcard("tm:jobs") == 0

    def test_the_unavailable_message_carries_the_workers_reason(self, jobs_client, redis):
        report = {**WORKER_REPORT, "jev": {"available": False, "reason": "No Jev key is set on the worker."}}
        redis.set("tm:capabilities", json.dumps(report))
        reply = post_batch(jobs_client, spec=make_spec(fusion_method="jev"))
        assert "No Jev key is set on the worker." in reply.json()["detail"]["message"]

    def test_method_unavailable_with_no_worker_running(self, jobs_client, worker_up):
        worker_up.register_death()
        reply = post_batch(jobs_client)
        assert code_of(reply) == (503, "method_unavailable")
        assert "No worker is running" in reply.json()["detail"]["message"]

    def test_a_jev_job_of_2001_rows_is_method_unavailable_and_2000_is_not(self, jobs_client, redis):
        spec = make_spec(matching_method="jev", fusion_method="jev")
        assert (
            post_batch(jobs_client, data=make_csv(2000), spec=spec, key="key-2000-0123456").status_code == 201
        )
        assert code_of(post_batch(jobs_client, data=make_csv(2001), spec=spec)) == (503, "method_unavailable")
        one_method = make_spec(fusion_method="jev")
        assert code_of(post_batch(jobs_client, data=make_csv(2001), spec=one_method)) == (
            503,
            "method_unavailable",
        )
        assert (
            post_batch(jobs_client, data=make_csv(2001), spec=make_spec(), key="key-splink-01234").status_code
            == 201
        )

    def test_the_jev_row_cap_follows_the_setting(self, jobs_settings, redis, worker_up):
        client = TestClient(create_app(replace(jobs_settings, jev_max_rows=5)))
        spec = make_spec(fusion_method="jev")
        assert post_batch(client, data=make_csv(5), spec=spec, key="key-five-0123456").status_code == 201
        assert code_of(post_batch(client, data=make_csv(6), spec=spec)) == (503, "method_unavailable")

    def test_a_malformed_multipart_body_is_request_invalid(self, jobs_client):
        reply = jobs_client.post(
            "/api/jobs/batch",
            content=b"this is not multipart",
            headers={"Content-Type": "multipart/form-data; boundary=xyz", "Idempotency-Key": KEY},
        )
        assert code_of(reply) == (422, "request_invalid")

    def test_other_routes_keep_the_default_answer_for_a_malformed_body(self, client):
        reply = client.post(
            "/api/sources/preview",
            content=b"this is not multipart",
            headers={"Content-Type": "multipart/form-data; boundary=xyz"},
        )
        assert reply.status_code in (400, 422)
        assert isinstance(reply.json()["detail"], str | list)


class TestCheckOrder:
    """The order of the table in the plan: an earlier check answers before a later one."""

    def test_jobs_disabled_comes_before_the_key_check(self, jobs_settings):
        client = TestClient(create_app(replace(jobs_settings, jobs_enabled=False)))
        assert code_of(post_batch(client, key=None)) == (503, "jobs_disabled")

    def test_the_key_check_comes_before_the_size_check(self, jobs_client):
        assert code_of(post_batch(jobs_client, key=None, data=b"x" * (MAX_UPLOAD_BYTES + 1))) == (
            400,
            "idempotency_key_required",
        )

    def test_the_size_check_comes_before_the_queue_check(self, jobs_settings):
        client = TestClient(
            create_app(replace(jobs_settings, redis_url=f"redis://127.0.0.1:{free_port()}/0"))
        )
        assert code_of(post_batch(client, data=b"x" * (MAX_UPLOAD_BYTES + 1))) == (413, "file_too_large")

    def test_the_queue_check_comes_before_the_csv_checks(self, jobs_settings):
        client = TestClient(
            create_app(replace(jobs_settings, redis_url=f"redis://127.0.0.1:{free_port()}/0"))
        )
        assert code_of(post_batch(client, data=b"")) == (503, "queue_unavailable")

    def test_a_repeat_is_answered_before_any_later_check(self, jobs_client, worker_up):
        assert post_batch(jobs_client).status_code == 201
        worker_up.register_death()  # now a new job would be method_unavailable
        assert post_batch(jobs_client).status_code == 200
        assert code_of(post_batch(jobs_client, data=b"", key="key-another-01234")) == (422, "csv_empty")

    def test_the_conflict_comes_before_the_csv_checks(self, jobs_client):
        assert post_batch(jobs_client).status_code == 201
        assert code_of(post_batch(jobs_client, data=b"")) == (409, "idempotency_conflict")

    def test_csv_checks_come_before_the_spec_check_and_the_spec_before_the_mapping(self, jobs_client):
        assert code_of(post_batch(jobs_client, data=b"", spec="not json")) == (422, "csv_empty")
        assert code_of(post_batch(jobs_client, spec="not json")) == (422, "spec_invalid")
        bad_everything = make_spec(
            source_name="forbes", mappings=[{"source_column": "Nope", "target_column": "name"}] * 2
        )
        assert code_of(post_batch(jobs_client, spec=bad_everything)) == (422, "mapping_unknown_column")

    def test_id_checks_come_before_the_source_name_and_the_methods(self, jobs_client):
        data = b"Company ID,Company Name,Country\n1,A,CA\n1,B,CA\n"
        spec = make_spec(source_name="forbes", matching_method="jev", fusion_method="calibrated")
        assert code_of(post_batch(jobs_client, data=data, spec=spec)) == (422, "id_duplicate")

    def test_the_source_name_comes_before_the_method_combination_and_that_before_availability(
        self, jobs_client, redis
    ):
        redis.set("tm:capabilities", json.dumps({}))
        both = make_spec(source_name="forbes", matching_method="jev", fusion_method="calibrated")
        assert code_of(post_batch(jobs_client, spec=both)) == (409, "source_name_taken")
        combo = make_spec(matching_method="jev", fusion_method="calibrated")
        assert code_of(post_batch(jobs_client, spec=combo)) == (422, "method_combination_unsupported")
        assert code_of(post_batch(jobs_client, spec=make_spec(fusion_method="calibrated"))) == (
            503,
            "method_unavailable",
        )


class TestListAndGet:
    def make_jobs(self, client: TestClient, n: int) -> list[str]:
        return [
            post_batch(client, key=f"key-list-{i:07d}", data=make_csv(i + 1)).json()["job_id"]
            for i in range(n)
        ]

    def test_lists_newest_first_with_a_total_and_pages(self, jobs_client):
        ids = self.make_jobs(jobs_client, 5)
        page = JobPage.model_validate(jobs_client.get("/api/jobs").json())
        assert page.total == 5 and [j.job_id for j in page.items] == ids[::-1]
        second = jobs_client.get("/api/jobs", params={"limit": 2, "offset": 2}).json()
        assert second["total"] == 5 and [j["job_id"] for j in second["items"]] == ids[::-1][2:4]
        beyond = jobs_client.get("/api/jobs", params={"offset": 10}).json()
        assert beyond == {"items": [], "total": 5}

    def test_an_empty_list(self, jobs_client):
        assert jobs_client.get("/api/jobs").json() == {"items": [], "total": 0}

    def test_filters_by_state_and_counts_only_those(self, jobs_client, redis):
        ids = self.make_jobs(jobs_client, 4)
        redis.hset(f"tm:job:{ids[0]}", "state", "failed")
        redis.hset(f"tm:job:{ids[2]}", "state", "failed")
        redis.hset(f"tm:job:{ids[1]}", "state", "running")
        failed = jobs_client.get("/api/jobs", params={"state": "failed"}).json()
        assert failed["total"] == 2 and [j["job_id"] for j in failed["items"]] == [ids[2], ids[0]]
        paged = jobs_client.get("/api/jobs", params={"state": "failed", "limit": 1, "offset": 1}).json()
        assert paged["total"] == 2 and [j["job_id"] for j in paged["items"]] == [ids[0]]
        assert jobs_client.get("/api/jobs", params={"state": "succeeded"}).json() == {"items": [], "total": 0}

    def test_a_job_with_an_unreadable_record_is_skipped(self, jobs_client, redis):
        ids = self.make_jobs(jobs_client, 2)
        redis.hset(f"tm:job:{ids[0]}", "state", "paused")
        page = jobs_client.get("/api/jobs").json()
        assert [j["job_id"] for j in page["items"]] == [ids[1]]

    def test_the_status_shows_the_workers_progress(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        redis.hset(
            f"tm:job:{job_id}",
            mapping={
                "state": "running",
                "stage": "matching",
                "started_at": "2026-11-30T14:05:11Z",
                "chunks_total": "5",
            },
        )
        states = ["succeeded", "succeeded", "running", "queued", "queued"]
        for k, state in enumerate(states):
            redis.hset(f"tm:job:{job_id}:chunks", str(k), json.dumps({"state": state, "rows": 2000}))
        job = jobs_client.get(f"/api/jobs/{job_id}").json()
        assert (job["state"], job["stage"], job["started_at"]) == (
            "running",
            "matching",
            "2026-11-30T14:05:11Z",
        )
        assert job["chunks"] == {
            "total": 5,
            "queued": 2,
            "running": 1,
            "succeeded": 2,
            "failed": 0,
            "skipped": 0,
        }

    def test_a_failed_job_shows_its_error_and_a_finished_one_its_run(self, jobs_client, redis):
        failed = post_batch(jobs_client, key="key-failed-012345").json()["job_id"]
        redis.hset(
            f"tm:job:{failed}",
            mapping={
                "state": "failed",
                "stage": "fusing",
                "error_code": "fusion_failed",
                "error_message": "Fusion failed.",
                "finished_at": "2026-11-30T14:09:00Z",
            },
        )
        done = post_batch(jobs_client, key="key-done-0123456").json()["job_id"]
        redis.hset(
            f"tm:job:{done}",
            mapping={"state": "succeeded", "stage": "done", "run_id": "upload-20261130-140509-3f9a1c7e"},
        )
        bad = jobs_client.get(f"/api/jobs/{failed}").json()
        assert (
            bad["error"] == {"code": "fusion_failed", "message": "Fusion failed."} and bad["run_id"] is None
        )
        good = jobs_client.get(f"/api/jobs/{done}").json()
        assert good["run_id"] == "upload-20261130-140509-3f9a1c7e" and good["error"] is None

    def test_transitional_worker_fields_are_hidden_until_their_final_state(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        redis.hset(
            f"tm:job:{job_id}",
            mapping={
                "state": "running",
                "error_code": "fusion_failed",
                "error_message": "Fusion failed.",
                "run_id": "upload-20261130-140509-3f9a1c7e",
            },
        )
        running = jobs_client.get(f"/api/jobs/{job_id}").json()
        assert running["error"] is None and running["run_id"] is None


class TestRetry:
    def fail(self, redis: Redis, job_id: str) -> None:
        redis.hset(
            f"tm:job:{job_id}",
            mapping={
                "state": "failed",
                "stage": "matching",
                "error_code": "matching_failed",
                "finished_at": "2026-11-30T14:09:00Z",
            },
        )

    def retry(self, client: TestClient, job_id: str, key: str = "key-retry-0123456"):
        return client.post(f"/api/jobs/{job_id}/retry", headers={"Idempotency-Key": key})

    def test_a_failed_job_gets_a_new_job_that_copies_its_spec_and_input(
        self, jobs_client, jobs_settings, redis
    ):
        data = make_csv(6)
        old = post_batch(jobs_client, data=data, spec=make_spec(fusion_method="calibrated")).json()["job_id"]
        self.fail(redis, old)
        reply = self.retry(jobs_client, old)
        assert reply.status_code == 201
        new = JobStatus.model_validate(reply.json())
        assert new.job_id != old and new.retry_of == old and (new.state, new.stage) == ("queued", "queued")
        assert (new.source_name, new.filename, new.n_rows, new.fusion_method) == (
            "acme_list",
            "acme.csv",
            6,
            "calibrated",
        )
        folder = jobs_settings.jobs_dir / new.job_id
        assert (folder / "input" / "upload.csv").read_bytes() == data
        spec = json.loads((folder / "spec.json").read_text())
        jsonschema.validate(spec, schema("job_spec"), format_checker=jsonschema.FormatChecker())
        assert (spec["job_id"], spec["retry_of"], spec["mappings"]) == (new.job_id, old, MAPPINGS)
        assert hash_of(redis, new.job_id)["retry_of"] == old
        assert f"{new.job_id}-prepare" in queued(redis)
        assert hash_of(redis, old)["state"] == "failed"  # the failed job is left as it was

    def test_the_same_retry_again_returns_the_same_new_job(self, jobs_client, redis):
        old = post_batch(jobs_client).json()["job_id"]
        self.fail(redis, old)
        first = self.retry(jobs_client, old)
        again = self.retry(jobs_client, old)
        assert (first.status_code, again.status_code) == (201, 200)
        assert first.json()["job_id"] == again.json()["job_id"]
        assert queued(redis).count(f"{first.json()['job_id']}-prepare") == 1

    def test_concurrent_retry_keys_make_one_child_for_the_failed_parent(self, jobs_client, redis):
        old = post_batch(jobs_client).json()["job_id"]
        self.fail(redis, old)
        keys = [f"key-retry-{n:08d}" for n in range(16)]

        with ThreadPoolExecutor(16) as pool:
            replies = list(pool.map(lambda key: self.retry(jobs_client, old, key=key), keys))

        assert sorted(reply.status_code for reply in replies) == [200] * 15 + [201]
        child_ids = {reply.json()["job_id"] for reply in replies}
        assert len(child_ids) == 1 and redis.zcard("tm:jobs") == 2
        child_id = child_ids.pop()
        assert queued(redis).count(f"{child_id}-prepare") == 1
        entries = [json.loads(redis.get(f"tm:idem:{key}")) for key in keys]
        assert {(entry["hash"], entry["job_id"]) for entry in entries} == {(entries[0]["hash"], child_id)}

        other = post_batch(jobs_client, key="key-other-parent1").json()["job_id"]
        self.fail(redis, other)
        assert all(
            code_of(self.retry(jobs_client, other, key=key)) == (409, "idempotency_conflict") for key in keys
        )

    def test_a_retry_of_a_retry_works(self, jobs_client, redis):
        first = post_batch(jobs_client).json()["job_id"]
        self.fail(redis, first)
        second = self.retry(jobs_client, first).json()["job_id"]
        self.fail(redis, second)
        third = self.retry(jobs_client, second, key="key-retry-second1").json()
        assert third["retry_of"] == second

    @pytest.mark.parametrize("state", ["queued", "running", "succeeded"])
    def test_a_job_that_has_not_failed_is_409(self, jobs_client, redis, state):
        job_id = post_batch(jobs_client).json()["job_id"]
        redis.hset(f"tm:job:{job_id}", "state", state)
        assert code_of(self.retry(jobs_client, job_id)) == (409, "job_not_failed")

    def test_a_job_whose_files_are_gone_is_404(self, jobs_client, jobs_settings, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        self.fail(redis, job_id)
        (jobs_settings.jobs_dir / job_id / "spec.json").unlink()
        assert code_of(self.retry(jobs_client, job_id)) == (404, "job_not_found")

    def test_a_retry_checks_that_the_methods_are_available_now(self, jobs_client, redis):
        old = post_batch(jobs_client, spec=make_spec(fusion_method="jev")).json()["job_id"]
        self.fail(redis, old)
        redis.set("tm:capabilities", json.dumps(report_without("jev")))
        assert code_of(self.retry(jobs_client, old)) == (503, "method_unavailable")


class TestCapabilitiesWithJobs:
    def test_reports_the_limits_and_what_the_worker_offers(self, jobs_client):
        caps = jobs_client.get("/api/capabilities").json()
        assert (caps["jobs_available"], caps["workers"], caps["chunk_rows"], caps["jev_max_rows"]) == (
            True,
            1,
            2000,
            2000,
        )
        assert caps["matching"]["jev"]["available"] and caps["fusion"]["calibrated"]["available"]


def test_the_api_key_still_guards_the_job_routes(jobs_settings, redis, worker_up):
    client = TestClient(create_app(replace(jobs_settings, api_key="s3cret-key-0123456789")))
    assert post_batch(client).status_code == 401
    ok = client.post(
        "/api/jobs/single",
        json={"entry": {"name": "A"}},
        headers={"Idempotency-Key": KEY, "X-API-Key": "s3cret-key-0123456789"},
    )
    assert ok.status_code == 201


def test_settings_with_no_jobs_dir_yet_create_it(jobs_settings: Settings, redis, worker_up):
    assert not jobs_settings.jobs_dir.exists()
    client = TestClient(create_app(jobs_settings))
    assert post_batch(client).status_code == 201
    assert jobs_settings.jobs_dir.is_dir()
