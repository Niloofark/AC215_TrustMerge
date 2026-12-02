import json

import pytest
from redis import Redis

from tm_worker.main import main


@pytest.mark.parametrize(("rows", "chunks"), [(1, 1), (201, 2)])
def test_run_once_uses_only_staged_files(world, rows, chunks, monkeypatch):
    job_id = world.make_job(rows=rows, enqueue=False)
    job = world.jobs / job_id

    def no_redis(*args, **kwargs):
        pytest.fail("run-once opened a Redis connection")

    monkeypatch.setattr(Redis, "from_url", no_redis)
    assert main(["run-once", str(job)], world.env) == 0
    (result,) = (job / "results").iterdir()
    assert json.loads((result / "run.json").read_text())["added_source"] == "acme_list"
    assert (result / "candidates.csv").is_file()
    assert len(world.calls("match")) == chunks
    assert len(world.calls("merge")) == int(chunks > 1)
    before = (result / "fused.csv").read_bytes()
    assert main(["run-once", str(job)], world.env) == 1
    assert len(world.calls("fusion")) == 1
    assert (result / "fused.csv").read_bytes() == before


def test_failure_then_retry(world):
    job = world.jobs / world.make_job(enqueue=False)
    world.set_control(exit={"fusion": 2})
    assert main(["run-once", str(job)], world.env) == 1
    assert not (job / "results").exists()
    assert not list(job.glob(".attempt-*"))
    world.set_control()
    assert main(["run-once", str(job)], world.env) == 0


@pytest.mark.parametrize(
    "change",
    [
        {"job_id": "abc"},
        {"source_name": "invalid/source"},
        {"created_at": "yesterday"},
        {"fusion_method": "calibrated"},
        {"matching_method": "jev"},
        {"mappings": []},
    ],
)
def test_rejects_unusable_specs_before_stages(world, change):
    job = world.jobs / world.make_job(enqueue=False)
    spec = job / "spec.json"
    spec.write_text(json.dumps(json.loads(spec.read_text()) | change))
    assert main(["run-once", str(job)], world.env) == 1
    assert not world.calls()
    assert not (job / "results").exists()
