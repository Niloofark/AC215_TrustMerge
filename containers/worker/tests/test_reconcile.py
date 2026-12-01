"""Reconcile: a job whose worker died fails with worker_lost, and a live one is left alone."""

from __future__ import annotations

import threading
import time

import pytest
from jobkit import mark_running
from redis.exceptions import RedisError
from rq.job import JobStatus

from tm_worker import main as worker_main
from tm_worker import reconcile
from tm_worker.reconcile import Reconciler
from tm_worker.settings import load_settings
from tm_worker.state import Ctx


@pytest.fixture
def rec(world):
    with Ctx(load_settings()) as ctx:
        yield Reconciler(ctx)


def running(world, chunks: int | None = 1, **kwargs) -> str:
    job_id = world.make_job(enqueue=False, **kwargs)
    mark_running(world, job_id, chunks)
    return job_id


def lease(world, job_id: str, step: str) -> None:
    world.redis.set(f"tm:job:{job_id}:lease:{step}", "w1", ex=30)


def enqueue_chunk(world, job_id: str, k: int = 0, status: JobStatus | None = None) -> None:
    world.queue("tm-default").enqueue(
        "tm_worker.tasks.match_chunk", args=[job_id, k], job_id=f"{job_id}-chunk-{k:03d}"
    )
    if status is not None:
        job = world.rq_job(f"{job_id}-chunk-{k:03d}")
        world.queue("tm-default").remove(job)
        job.set_status(status)


def two_passes(rec: Reconciler) -> list[str]:
    assert rec.run_pass() == []  # one pass never fails a job
    return rec.run_pass()


class TestDeadSteps:
    def test_a_lease_left_to_expire_gives_worker_lost_on_the_second_pass(self, world, rec):
        job_id = running(world)
        world.redis.set(
            f"tm:job:{job_id}:claim:chunk-000", "1"
        )  # the chunk was taken, then its lease expired
        assert two_passes(rec) == [job_id]
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "worker_lost",
            "matching",
        )
        assert record["error_message"] == "The worker stopped while this job was running."
        assert record["finished_at"].endswith("Z")

    def test_a_live_lease_is_left_alone(self, world, rec):
        job_id = running(world)
        lease(world, job_id, "chunk-000")
        assert rec.run_pass() == [] and rec.run_pass() == [] and rec.run_pass() == []
        assert world.record(job_id)["state"] == "running"

    def test_a_queued_chunk_rq_job_is_left_alone(self, world, rec):
        job_id = running(world)
        enqueue_chunk(world, job_id)
        assert rec.run_pass() == [] and rec.run_pass() == []
        assert world.record(job_id)["state"] == "running"

    def test_an_rq_job_left_in_started_with_an_expired_lease_gives_worker_lost(self, world, rec):
        job_id = running(world)
        enqueue_chunk(world, job_id, status=JobStatus.STARTED)  # RQ keeps `started` ~10 minutes after a kill
        world.redis.set(f"tm:job:{job_id}:claim:chunk-000", "1")
        assert world.rq_job(f"{job_id}-chunk-000").get_status() == JobStatus.STARTED
        assert two_passes(rec) == [job_id]
        assert world.record(job_id)["error_code"] == "worker_lost"

    def test_a_started_rq_job_with_a_live_lease_is_alive(self, world, rec):
        job_id = running(world)
        enqueue_chunk(world, job_id, status=JobStatus.STARTED)
        lease(world, job_id, "chunk-000")
        assert rec.run_pass() == [] and rec.run_pass() == []

    def test_a_chunk_whose_rq_job_is_gone_and_never_wrote_running_gives_worker_lost(self, world, rec):
        job_id = running(world)  # chunk entry still `queued`, no claim, no lease, no RQ job
        assert world.chunks(job_id)[0]["state"] == "queued"
        assert two_passes(rec) == [job_id]

    def test_a_finished_or_failed_rq_job_is_not_alive(self, world, rec):
        job_id = running(world)
        enqueue_chunk(world, job_id, status=JobStatus.FINISHED)
        assert two_passes(rec) == [job_id]

    def test_a_won_reduce_enqueue_claim_with_no_reduce_job_gives_worker_lost(self, world, rec):
        job_id = running(world)
        world.redis.sadd(f"tm:job:{job_id}:ok", "0")  # the only chunk succeeded
        world.redis.set(f"tm:job:{job_id}:claim:reduce-enqueue", "1")  # the winner died before it enqueued
        assert two_passes(rec) == [job_id]

    def test_a_queued_reduce_job_is_left_alone(self, world, rec):
        job_id = running(world)
        world.redis.sadd(f"tm:job:{job_id}:ok", "0")
        world.queue("tm-high").enqueue("tm_worker.tasks.reduce", args=[job_id], job_id=f"{job_id}-reduce")
        assert rec.run_pass() == [] and rec.run_pass() == []

    def test_a_reduce_holding_its_lease_is_alive(self, world, rec):
        job_id = running(world)
        world.redis.sadd(f"tm:job:{job_id}:ok", "0")
        lease(world, job_id, "reduce")
        assert rec.run_pass() == [] and rec.run_pass() == []

    def test_prepare_that_died_before_the_split_gives_worker_lost(self, world, rec):
        job_id = running(world, chunks=None)  # running, no chunks_total yet
        assert two_passes(rec) == [job_id]
        lease_job = running(world, chunks=None)
        lease(world, lease_job, "prepare")
        assert rec.run_pass() == []

    def test_one_dead_step_fails_the_job_even_when_the_others_are_alive(self, world, rec):
        job_id = running(world, chunks=3)
        lease(world, job_id, "chunk-000")
        enqueue_chunk(world, job_id, 1)  # chunk 2 has nothing
        assert two_passes(rec) == [job_id]
        assert world.record(job_id)["error_code"] == "worker_lost"

    def test_a_succeeded_chunk_is_not_a_step_any_more(self, world, rec):
        job_id = running(world, chunks=2)
        world.redis.sadd(f"tm:job:{job_id}:ok", "0")
        lease(world, job_id, "chunk-001")
        assert rec.run_pass() == [] and rec.run_pass() == []

    def test_a_step_that_comes_back_to_life_starts_the_count_again(self, world, rec):
        job_id = running(world)
        assert rec.run_pass() == []  # dead once
        lease(world, job_id, "chunk-000")
        assert rec.run_pass() == []  # alive again: forgiven
        world.redis.delete(f"tm:job:{job_id}:lease:chunk-000")
        assert rec.run_pass() == []  # dead once more, not twice
        assert rec.run_pass() == [job_id]

    def test_finished_jobs_are_ignored(self, world, rec):
        ok = running(world)
        world.redis.hset(f"tm:job:{ok}", mapping={"state": "succeeded", "stage": "done"})
        bad = running(world)
        world.redis.hset(f"tm:job:{bad}", mapping={"state": "failed", "error_code": "matching_failed"})
        assert two_passes(rec) == []
        assert world.record(bad)["error_code"] == "matching_failed"

    def test_a_failure_already_recorded_is_not_overwritten(self, world, rec):
        job_id = running(world)
        assert rec.run_pass() == []
        world.redis.hset(f"tm:job:{job_id}", mapping={"error_code": "stage_timeout", "state": "failed"})
        assert rec.run_pass() == []
        assert world.record(job_id)["error_code"] == "stage_timeout"


class TestQueuedJobs:
    def test_a_queued_job_over_a_minute_old_with_no_prepare_job_gives_worker_lost(self, world, rec):
        job_id = world.make_job(enqueue=False, age_s=120)
        assert two_passes(rec) == [job_id]
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == ("failed", "worker_lost", "queued")

    def test_a_young_queued_job_may_not_be_enqueued_yet(self, world, rec):
        world.make_job(enqueue=False, age_s=10)
        assert rec.run_pass() == [] and rec.run_pass() == []

    def test_an_old_queued_job_whose_prepare_waits_in_the_queue_is_left_alone(self, world, rec):
        job_id = world.make_job(age_s=3600)  # a long queue: prepare is still waiting
        assert rec.run_pass() == [] and rec.run_pass() == []
        assert world.record(job_id)["state"] == "queued"

    def test_a_queued_job_with_a_live_prepare_lease_is_left_alone(self, world, rec):
        job_id = world.make_job(enqueue=False, age_s=300)
        lease(world, job_id, "prepare")
        assert rec.run_pass() == [] and rec.run_pass() == []


def test_the_newest_jobs_are_looked_at_and_a_record_that_is_gone_is_skipped(world, rec):
    world.redis.zadd("tm:jobs", {"0123456789abcdef": time.time()})  # in the list, no hash
    assert two_passes(rec) == []


def test_an_old_lost_job_is_checked_behind_one_thousand_newer_terminal_jobs(world, rec):
    lost = running(world, age_s=7200)
    pipe = world.redis.pipeline(transaction=False)
    now = time.time()
    for index in range(1000):
        job_id = f"{index:016x}"
        pipe.hset(f"tm:job:{job_id}", mapping={"state": "succeeded", "stage": "done"})
        pipe.zadd("tm:jobs", {job_id: now + index})
    pipe.execute()
    assert two_passes(rec) == [lost]
    assert world.record(lost)["error_code"] == "worker_lost"


class TestLoop:
    def test_a_redis_error_is_logged_and_the_loop_goes_on(self, world, monkeypatch, caplog):
        calls = []
        stop = threading.Event()

        def flaky(self, now=None):
            calls.append(1)
            if len(calls) == 1:
                raise RedisError("restarting")
            if len(calls) == 2:
                raise ValueError("odd")  # an unexpected error does not end the loop either
            if len(calls) >= 4:
                stop.set()
            return []

        monkeypatch.setattr(Reconciler, "run_pass", flaky)
        with Ctx(load_settings()) as ctx:
            thread = threading.Thread(target=reconcile.reconcile_loop, args=(ctx, stop, 0.01))
            thread.start()
            thread.join(timeout=10)
        assert not thread.is_alive() and len(calls) >= 4
        assert "RedisError" in caplog.text and "unexpected error" in caplog.text

    def test_it_runs_once_at_start_even_when_stopped_at_once(self, world, monkeypatch):
        calls = []
        monkeypatch.setattr(Reconciler, "run_pass", lambda self, now=None: calls.append(1) or [])
        stop = threading.Event()
        stop.set()
        with Ctx(load_settings()) as ctx:
            reconcile.reconcile_loop(ctx, stop, 30)
        assert calls == [1]

    @pytest.mark.parametrize(("hooks", "interval_s"), [("0", 30), ("1", 3)])
    def test_recovery_scans_run_faster_only_with_test_hooks(self, world, monkeypatch, hooks, interval_s):
        monkeypatch.setenv("TM_TEST_HOOKS", hooks)
        monkeypatch.setenv("TM_TEST_RECOVERY_TTL_S", "9")
        waits = []
        stop = threading.Event()
        monkeypatch.setattr(stop, "wait", lambda seconds: waits.append(seconds) or True)
        with Ctx(load_settings()) as ctx:
            reconcile.reconcile_loop(ctx, stop)
        assert waits == [interval_s]

    def test_the_worker_starts_the_reconcile_thread(self, world, monkeypatch):
        started = threading.Event()
        monkeypatch.setattr(worker_main, "reconcile_loop", lambda ctx, stop: started.set())

        class NoWork:
            def work(self) -> None:
                started.wait(5)

        monkeypatch.setattr(worker_main, "build_worker", lambda conn: NoWork())
        assert worker_main.main([], env=world.env) == 0
        assert started.is_set()
