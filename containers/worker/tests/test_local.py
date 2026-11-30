"""`tm-worker submit-local`: a job without the API."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import pytest
from jobkit import write_rows

from tm_worker import local
from tm_worker import main as worker_main
from tm_worker.reconcile import Reconciler
from tm_worker.settings import load_settings
from tm_worker.state import Ctx, lease_key

REPO = Path(__file__).resolve().parents[3]
SHARED = REPO / "docs" / "shared_formats"
RECORD_SCHEMA = json.loads((SHARED / "job_record.schema.json").read_text())
SPEC_SCHEMA = json.loads((SHARED / "job_spec.schema.json").read_text())
SAMPLE = REPO / "docs" / "evidence" / "ms3-pipelines"


def submit(world, upload: Path, mapping: Path, *extra: str) -> tuple[int, str]:
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = worker_main.main(["submit-local", str(upload), str(mapping), *extra], env=world.env)
    return code, out.getvalue().strip()


def test_it_starts_a_job_the_way_the_api_does_and_the_worker_finishes_it(world):
    code, job_id = submit(world, SAMPLE / "sample_upload.csv", SAMPLE / "sample_upload_mapping.csv")
    assert code == 0 and re.fullmatch(r"[0-9a-f]{16}", job_id)
    spec = json.loads((world.jobs / job_id / "spec.json").read_text())
    jsonschema.validate(spec, SPEC_SCHEMA)
    assert (spec["source_name"], spec["n_rows"], spec["filename"], spec["retry_of"]) == (
        "sample_upload",
        10,
        "sample_upload.csv",
        None,
    )
    assert [(m["source_column"], m["target_column"]) for m in spec["mappings"]][:2] == [
        ("ref", "id"),
        ("company_name", "name"),
    ]
    assert (world.jobs / job_id / "input" / "upload.csv").read_bytes() == (
        SAMPLE / "sample_upload.csv"
    ).read_bytes()
    record = world.record(job_id)
    jsonschema.validate(record, RECORD_SCHEMA)
    assert (record["state"], record["stage"], record["input_kind"]) == ("queued", "queued", "batch")
    assert record["enqueued_at"].endswith("Z") and "idempotency_key" not in record
    assert world.redis.zscore("tm:jobs", job_id) is not None
    prepare = world.rq_job(f"{job_id}-prepare")
    assert (prepare.func_name, list(prepare.args), prepare.origin, prepare.timeout) == (
        "tm_worker.tasks.prepare",
        [job_id],
        "tm-high",
        1200,
    )
    world.work()
    record = world.record(job_id)
    assert record["state"] == "succeeded" and (world.app_runs / record["run_id"] / "fused.csv").is_file()


def test_ids_that_already_have_the_prefix_are_not_prefixed_twice(world):
    _, job_id = submit(world, SAMPLE / "sample_upload.csv", SAMPLE / "sample_upload_mapping.csv")
    world.work()
    first = (world.jobs / job_id / "input" / "data" / "sample_upload.csv").read_text().splitlines()[1]
    assert first.startswith("sample_upload:S01,")


def test_the_methods_can_be_chosen(world):
    _, job_id = submit(
        world,
        SAMPLE / "sample_upload.csv",
        SAMPLE / "sample_upload_mapping.csv",
        "--fusion-method",
        "calibrated",
    )
    assert world.record(job_id)["fusion_method"] == "calibrated"


@pytest.mark.parametrize(
    ("mapping_text", "message"),
    [
        ("source_dataset,source_column,target_dataset,target_column\na,x,t,id\nb,y,t,name\n", "exactly one"),
        ("source_dataset,source_column,target_dataset,target_column\n", "exactly one"),
    ],
)
def test_a_mapping_for_more_than_one_source_or_none_is_refused(world, mapping_text, message):
    upload = world.root / "u.csv"
    write_rows(upload, ["x", "y"], [["1", "2"]])
    mapping = world.root / "m.csv"
    mapping.write_text(mapping_text)
    code, out = submit(world, upload, mapping)
    assert code == 1 and message in out
    assert world.redis.zcard("tm:jobs") == 0


def test_an_upload_with_no_data_rows_is_refused(world):
    upload = world.root / "u.csv"
    write_rows(upload, ["x", "y"], [])
    code, out = submit(world, upload, SAMPLE / "sample_upload_mapping.csv")
    assert code == 1 and "no data rows" in out


def test_a_missing_file_is_a_clean_failure(world):
    code, out = submit(world, world.root / "nope.csv", SAMPLE / "sample_upload_mapping.csv")
    assert code == 1 and "FAILED" in out


def test_an_empty_file_is_refused(world):
    upload = world.root / "u.csv"
    upload.write_text("")
    with Ctx(load_settings()) as ctx, pytest.raises(local.SubmitError, match="empty"):
        local.submit_local(ctx, upload, SAMPLE / "sample_upload_mapping.csv")


def test_a_copy_failure_cleans_the_temp_folder_and_redis_record(world, monkeypatch):
    def fail_copy(*args):
        raise OSError("copy failed")

    monkeypatch.setattr(local.shutil, "copyfile", fail_copy)
    with Ctx(load_settings()) as ctx, pytest.raises(OSError, match="copy failed"):
        local.submit_local(ctx, SAMPLE / "sample_upload.csv", SAMPLE / "sample_upload_mapping.csv")
    assert not list(world.jobs.glob("*"))
    assert not list(world.jobs.glob(".tmp-*"))
    assert world.redis.zcard("tm:jobs") == 0
    assert not world.redis.keys("tm:job:*")


def test_reconcile_finishes_a_submission_interrupted_after_rename(world, monkeypatch):
    real_enqueue = local.enqueue_prepare

    def fail_enqueue(*args):
        raise OSError("queue unavailable")

    monkeypatch.setattr(local, "enqueue_prepare", fail_enqueue)
    with Ctx(load_settings()) as ctx, pytest.raises(OSError, match="queue unavailable"):
        local.submit_local(ctx, SAMPLE / "sample_upload.csv", SAMPLE / "sample_upload_mapping.csv")
    job_id = world.redis.zrange("tm:jobs", 0, -1)[0].decode()
    assert (world.jobs / job_id / local.READY_MARKER).is_file()
    assert world.record(job_id)["state"] == "queued"

    monkeypatch.setattr(local, "enqueue_prepare", real_enqueue)
    world.redis.hset(f"tm:job:{job_id}", "created_at", "2026-11-30T00:00:00Z")
    with Ctx(load_settings()) as ctx:
        reconciler = Reconciler(ctx)
        assert reconciler.run_pass() == []
        assert reconciler.run_pass() == []
    assert world.rq_job(f"{job_id}-prepare").func_name == "tm_worker.tasks.prepare"
    assert not (world.jobs / job_id / local.READY_MARKER).exists()


def test_reconcile_removes_a_partial_submit_only_after_its_uploader_is_dead(world):
    job_id = world.make_job(enqueue=False, age_s=300)
    tmp = world.jobs / f".tmp-{job_id}"
    (tmp / "input").mkdir(parents=True)
    (tmp / "input" / "upload.csv").write_text("partial")
    world.redis.set(lease_key(job_id, "submit-local"), "live", ex=30)
    with Ctx(load_settings()) as ctx:
        reconciler = Reconciler(ctx)
        assert reconciler.run_pass() == [] and reconciler.run_pass() == []
        assert tmp.is_dir() and world.record(job_id)["state"] == "queued"
        world.redis.delete(lease_key(job_id, "submit-local"))
        assert reconciler.run_pass() == []
        assert reconciler.run_pass() == [job_id]
    assert not tmp.exists()
    assert (world.record(job_id)["state"], world.record(job_id)["error_code"]) == (
        "failed",
        "worker_lost",
    )


def test_reconcile_waits_for_a_live_submit_lease_before_the_temp_folder_exists(world):
    job_id = world.make_job(enqueue=False, age_s=300)  # queued, and no .tmp folder yet
    world.redis.set(lease_key(job_id, "submit-local"), "live", ex=30)
    with Ctx(load_settings()) as ctx:
        reconciler = Reconciler(ctx)
        assert reconciler.run_pass() == [] and reconciler.run_pass() == []
        assert world.record(job_id)["state"] == "queued"
        world.redis.delete(lease_key(job_id, "submit-local"))  # the uploader died
        assert reconciler.run_pass() == []
        assert reconciler.run_pass() == [job_id]
    record = world.record(job_id)
    assert (record["state"], record["error_code"]) == ("failed", "worker_lost")
