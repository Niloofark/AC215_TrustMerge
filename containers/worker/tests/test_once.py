import json
import shutil

import pytest
from redis import Redis

from tm_worker import publish
from tm_worker.main import main
from tm_worker.once import run_once
from tm_worker.settings import load_settings
from tm_worker.stages import StepFailed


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
    for call in world.calls("match"):
        store = call["args"][call["args"].index("--model-store") + 1]
        assert str(job / ".attempt-") in store
        assert str(world.models) != store
    before = (result / "fused.csv").read_bytes()
    assert main(["run-once", str(job)], world.env) == 3
    assert len(world.calls("fusion")) == 1
    assert (result / "fused.csv").read_bytes() == before


def test_company_jev_run_uses_jev_matching_and_fusion(world, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-demo-key")
    job = world.jobs / world.make_job(rows=1, matching="jev", fusion="jev", enqueue=False)
    settings = load_settings(world.env | {"TM_JEV_ENABLED": "true", "TM_JEV_MAX_USD_PER_RUN": "0.25"})
    with pytest.raises(StepFailed, match="jev_unavailable"):
        run_once(load_settings(world.env), job)
    assert not world.calls()

    world.set_control(exit={"fusion": 3})
    with pytest.raises(StepFailed, match="jev_budget_exceeded"):
        run_once(settings, job)
    assert not (job / "results").exists()

    world.set_control()
    result = run_once(settings, job)
    assert (result / "fused.csv").is_file()
    matching = world.calls("jev-match")[-1]
    merge = world.calls("merge")[-1]
    fusion = world.calls("fusion")[-1]
    assert "0.100000" in matching["args"]
    assert "--jev-cutoff" in merge["args"]
    assert fusion["args"][:2] == ["--method", "jev"]
    assert "--jev-upload-only" not in fusion["args"]
    assert "0.150000" in fusion["args"]
    assert "OPENROUTER_API_KEY" in matching["env"] and "OPENROUTER_API_KEY" in fusion["env"]
    assert "OPENROUTER_API_KEY" not in merge["env"]
    assert "fake-demo-key" not in json.dumps([call["args"] for call in world.calls()])


@pytest.mark.parametrize("matching,fusion", [("jev", "tuned"), ("splink", "jev")])
def test_mixed_cloud_methods_only_pass_the_key_to_selected_stages(world, monkeypatch, matching, fusion):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-worker-key")
    job = world.jobs / world.make_job(rows=1, matching=matching, fusion=fusion, enqueue=False)
    spec = job / "spec.json"
    spec.write_text(json.dumps({**json.loads(spec.read_text()), "benchmark": "configured"}))
    result = run_once(load_settings(world.env | {"TM_JEV_ENABLED": "true"}), job)
    assert (result / "fused.csv").is_file()
    assert bool(world.calls("jev-match")) == (matching == "jev")
    assert world.calls("fusion")[0]["args"][:2] == ["--method", fusion]
    assert ("--jev-upload-only" in world.calls("fusion")[0]["args"]) == (fusion == "jev")
    for call in world.calls():
        use_key = call["kind"] == "jev-match" or (fusion == "jev" and call["kind"] == "fusion")
        assert ("OPENROUTER_API_KEY" in call["env"]) == use_key


def test_failure_then_retry(world):
    job = world.jobs / world.make_job(enqueue=False)
    world.set_control(exit={"fusion": 2})
    assert main(["run-once", str(job)], world.env) == 1
    assert not (job / "results").exists()
    assert not list(job.glob(".attempt-*"))
    (failure_log,) = (job / "logs").glob("*/reduce.log")
    assert "fake failure" in failure_log.read_text()
    world.set_control()
    assert main(["run-once", str(job)], world.env) == 0


@pytest.mark.parametrize(
    "change",
    [
        {"job_id": "abc"},
        {"source_name": "invalid/source"},
        {"created_at": "2026-12-01T00:00:00+00:00"},
        {"fusion_method": "calibrated"},
        {"matching_method": "jev"},
        {"mappings": [{"source_column": "Company ID", "target_column": "id"}]},
    ],
)
def test_rejects_unusable_specs_before_stages(world, change):
    job = world.jobs / world.make_job(enqueue=False)
    spec = job / "spec.json"
    spec.write_text(json.dumps(json.loads(spec.read_text()) | change))
    assert main(["run-once", str(job)], world.env) == 1
    assert not world.calls()
    assert not (job / "results").exists()


def test_incomplete_existing_result_is_a_failure(world):
    job = world.jobs / world.make_job(enqueue=False)
    assert main(["run-once", str(job)], world.env) == 0
    (result,) = (job / "results").iterdir()
    (result / "run.json").unlink()
    assert main(["run-once", str(job)], world.env) == 1
    assert len(world.calls("fusion")) == 1


@pytest.mark.parametrize(("complete", "exit_code"), [(True, 3), (False, 1)])
def test_concurrent_winner_is_checked_and_preserved(world, monkeypatch, complete, exit_code):
    job = world.jobs / world.make_job(enqueue=False)
    rename = publish.rename_into

    def publish_winner_first(staged, results, run_id):
        winner = results / run_id
        shutil.copytree(staged, winner)
        if not complete:
            (winner / "run.json").unlink()
        (winner / "winner.txt").write_text("first")
        return rename(staged, results, run_id)

    monkeypatch.setattr(publish, "rename_into", publish_winner_first)
    assert main(["run-once", str(job)], world.env) == exit_code
    (result,) = (job / "results").iterdir()
    assert (result / "winner.txt").read_text() == "first"


def test_cloud_deadline_stops_before_matching_another_chunk(world, monkeypatch):
    import time
    from types import SimpleNamespace

    from tm_worker import once
    from tm_worker.settings import load_settings
    from tm_worker.stages import StepFailed

    job = world.jobs / world.make_job(enqueue=False)
    deadline = time.monotonic() + 600
    # Move the deadline past after preparation. No matching subprocess may start.
    times = iter([deadline - 10, deadline + 1])
    monkeypatch.setattr(once, "time", SimpleNamespace(monotonic=lambda: next(times)))
    with pytest.raises(StepFailed, match="stage_timeout"):
        once.run_once(load_settings(world.env), job, stop_at=deadline)
    assert not world.calls("match")
