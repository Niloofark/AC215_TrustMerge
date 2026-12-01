"""Job state in Redis: guarded writes, claims and leases."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
from jobkit import mark_running
from redis.exceptions import RedisError

from tm_worker import state
from tm_worker.settings import load_settings

SHARED = Path(__file__).resolve().parents[3] / "docs" / "shared_formats"
RECORD_SCHEMA = json.loads((SHARED / "job_record.schema.json").read_text())
CHUNK_SCHEMA = json.loads((SHARED / "job_chunk.schema.json").read_text())


@pytest.fixture
def ctx(world):
    with state.Ctx(load_settings()) as context:
        yield context


def test_every_error_code_of_the_record_schema_has_a_fixed_message():
    codes = set(RECORD_SCHEMA["properties"]["error_code"]["enum"])
    assert set(state.ERROR_MESSAGES) == codes
    assert all(len(text) <= 500 for text in state.ERROR_MESSAGES.values())


class TestFailJob:
    def test_it_fails_a_running_job_in_one_redis_call(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id, 2)

        class OnlyEval:
            """Any other write, such as HSETNX then HSET, raises: a reader could see half a failure."""

            def eval(self, *args):
                return world.redis.eval(*args)

        only_eval = SimpleNamespace(redis=OnlyEval())
        assert state.fail_job(only_eval, job_id, "matching_failed", "matching") is True
        record = world.record(job_id)
        assert (record["state"], record["stage"], record["error_code"]) == (
            "failed",
            "matching",
            "matching_failed",
        )
        assert record["error_message"] == state.ERROR_MESSAGES["matching_failed"]
        assert record["finished_at"].endswith("Z")
        jsonschema.validate(record, RECORD_SCHEMA)

    def test_the_first_failure_wins(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id)
        assert state.fail_job(ctx, job_id, "stage_timeout", "matching") is True
        assert state.fail_job(ctx, job_id, "worker_lost") is False
        assert world.record(job_id)["error_code"] == "stage_timeout"

    def test_a_succeeded_job_is_never_failed(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id)
        run_id = "upload-20261130-140509-3f9a1c7e"
        assert state.reserve_publish(ctx, job_id, run_id)
        assert state.succeed_job(ctx, job_id, run_id)
        assert state.fail_job(ctx, job_id, "worker_lost") is False
        assert world.record(job_id)["state"] == "succeeded"

    def test_no_stage_keeps_the_current_one(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id, stage="merging")
        state.fail_job(ctx, job_id, "worker_lost")
        assert world.record(job_id)["stage"] == "merging"

    def test_a_job_with_no_record_is_left_alone(self, world, ctx):
        assert state.fail_job(ctx, "0123456789abcdef", "worker_lost") is False
        assert world.redis.exists("tm:job:0123456789abcdef") == 0


class TestGuardedWrites:
    def test_a_job_begins_only_from_queued(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        assert state.begin_job(ctx, job_id) is True
        record = world.record(job_id)
        assert (record["state"], record["stage"]) == ("running", "preparing")
        assert record["started_at"].endswith("Z")
        assert state.begin_job(ctx, job_id) is False

    def test_a_failed_job_does_not_begin(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        state.fail_job(ctx, job_id, "worker_lost")
        assert state.begin_job(ctx, job_id) is False
        assert world.record(job_id)["state"] == "failed"

    def test_the_stage_changes_only_while_the_job_is_running(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        assert state.set_stage(ctx, job_id, "fusing") is False  # still queued
        mark_running(world, job_id)
        assert state.set_stage(ctx, job_id, "fusing") is True
        state.fail_job(ctx, job_id, "worker_lost")
        assert state.set_stage(ctx, job_id, "publishing") is False
        assert world.record(job_id)["stage"] == "fusing"

    def test_the_split_writes_chunks_total_the_entries_and_the_stage_together(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id, stage="preparing")
        assert state.record_split(ctx, job_id, [200, 200, 50]) is True
        assert world.record(job_id)["chunks_total"] == "3"
        assert world.record(job_id)["stage"] == "matching"
        chunks = world.chunks(job_id)
        assert {k: (v["state"], v["rows"]) for k, v in chunks.items()} == {
            0: ("queued", 200),
            1: ("queued", 200),
            2: ("queued", 50),
        }
        for entry in chunks.values():
            jsonschema.validate(entry, CHUNK_SCHEMA)

    def test_the_split_is_refused_once_the_job_failed(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id, stage="preparing")
        state.fail_job(ctx, job_id, "worker_lost")
        assert state.record_split(ctx, job_id, [10]) is False
        assert "chunks_total" not in world.record(job_id)
        assert world.chunks(job_id) == {}

    def test_success_is_written_only_while_running_without_an_error(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        assert state.succeed_job(ctx, job_id, "r1") is False  # queued
        mark_running(world, job_id)
        assert state.succeed_job(ctx, job_id, "r1") is False  # not reserved
        assert state.reserve_publish(ctx, job_id, "r1") is True
        assert state.succeed_job(ctx, job_id, "r1") is True
        record = world.record(job_id)
        assert (record["state"], record["stage"], record["run_id"]) == ("succeeded", "done", "r1")
        assert state.succeed_job(ctx, job_id, "r2") is False

    def test_an_abort_with_a_stale_lock_token_changes_nothing(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id)
        assert state.reserve_publish(ctx, job_id, "r1")
        stale, owner = state.RecoveryLock(ctx, job_id), state.RecoveryLock(ctx, job_id)
        world.redis.set(state.publish_recovery_key(job_id), owner.token, ex=30)  # stale lost it to owner
        assert state.abort_publish(ctx, job_id, "r1", lock=stale) is False
        assert world.record(job_id)["state"] == "running"
        assert world.redis.get(state.publish_key(job_id)) == b"r1"
        assert state.abort_publish(ctx, job_id, "r1", lock=owner) is True
        assert (world.record(job_id)["state"], world.record(job_id)["error_code"]) == (
            "failed",
            "publish_failed",
        )

    def test_is_running_needs_the_state_and_no_error(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        assert state.is_running(ctx, job_id) is False
        mark_running(world, job_id)
        assert state.is_running(ctx, job_id) is True
        world.redis.hset(f"tm:job:{job_id}", "error_code", "matching_failed")
        assert state.is_running(ctx, job_id) is False


class TestClaimsAndChunks:
    def test_the_first_claim_wins_and_the_key_never_expires(self, world, ctx):
        assert state.take_claim(ctx, "j1", "chunk-000") is True
        assert state.take_claim(ctx, "j1", "chunk-000") is False
        assert state.take_claim(ctx, "j1", "chunk-001") is True
        assert world.redis.ttl("tm:job:j1:claim:chunk-000") == -1

    def test_a_chunk_entry_changes_only_its_own_fields(self, world, ctx):
        job_id = world.make_job(enqueue=False)
        mark_running(world, job_id, 2)
        state.update_chunk(ctx, job_id, 1, state="running", worker="w1")
        assert world.chunks(job_id)[1]["state"] == "running"
        assert world.chunks(job_id)[1]["rows"] == 10
        assert world.chunks(job_id)[0]["state"] == "queued"
        assert state.chunk_states(ctx, job_id)[1]["worker"] == "w1"

    def test_names_follow_the_plan(self):
        assert state.chunk_step(7) == "chunk-007"
        assert state.rq_id("abc", "chunk-007") == "abc-chunk-007"
        assert state.lease_key("abc", "reduce") == "tm:job:abc:lease:reduce"
        assert state.claim_key("abc", "reduce-enqueue") == "tm:job:abc:claim:reduce-enqueue"
        assert state.ok_key("abc") == "tm:job:abc:ok"


class TestLease:
    def test_it_holds_a_key_with_a_30_second_life_and_releases_it(self, world, ctx):
        with state.Lease(ctx, "j1", "prepare"):
            assert 0 < world.redis.ttl("tm:job:j1:lease:prepare") <= state.LEASE_TTL_S
        assert world.redis.exists("tm:job:j1:lease:prepare") == 0

    def test_the_test_timing_sets_a_short_redis_lease(self, world, monkeypatch):
        monkeypatch.setenv("TM_TEST_HOOKS", "1")
        monkeypatch.setenv("TM_TEST_RECOVERY_TTL_S", "9")
        waits = []
        with state.Ctx(load_settings()) as ctx:
            lease = state.Lease(ctx, "j1", "prepare")
            monkeypatch.setattr(lease._stop, "wait", lambda seconds: waits.append(seconds) or True)
            with lease:
                assert 0 < world.redis.ttl(state.lease_key("j1", "prepare")) <= 9
        assert waits == [3]

    def test_it_is_released_when_the_step_raises(self, world, ctx):
        with pytest.raises(ValueError), state.Lease(ctx, "j1", "reduce"):
            raise ValueError("boom")
        assert world.redis.exists("tm:job:j1:lease:reduce") == 0

    def test_it_is_renewed_while_the_step_runs(self, world, ctx, monkeypatch):
        monkeypatch.setattr(state, "LEASE_TTL_S", 2)
        monkeypatch.setattr(state, "LEASE_RENEW_S", 0.2)
        with state.Lease(ctx, "j1", "chunk-000"):
            time.sleep(2.6)  # longer than the 2 s life: only renewing keeps it
            assert world.redis.exists("tm:job:j1:lease:chunk-000") == 1

    def test_a_redis_error_while_renewing_is_logged_and_the_renewing_goes_on(self, world, ctx, monkeypatch):
        monkeypatch.setattr(state, "LEASE_RENEW_S", 0.05)
        real_set = ctx.redis.set
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if 2 <= calls["n"] <= 4:
                raise RedisError("restarting")
            return real_set(*args, **kwargs)

        ctx.redis.set = flaky
        with state.Lease(ctx, "j1", "chunk-000"):
            deadline = time.monotonic() + 5
            while calls["n"] < 7 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert calls["n"] >= 7  # the thread survived the errors and renewed again
            assert world.redis.exists("tm:job:j1:lease:chunk-000") == 1

    def test_the_holder_is_named(self, world, ctx):
        with state.Lease(ctx, "j1", "reduce"):
            assert world.redis.get("tm:job:j1:lease:reduce")

    def test_releasing_after_redis_died_does_not_raise(self, world, ctx):
        lease = state.Lease(ctx, "j1", "reduce")
        lease.__enter__()

        def dead(*args):
            raise RedisError("gone")

        ctx.redis.delete = dead
        lease.__exit__(None, None, None)


class TestRecoveryLock:
    def test_one_owner_at_a_time_and_only_the_owner_frees_it(self, world, ctx):
        first, second = state.RecoveryLock(ctx, "j1"), state.RecoveryLock(ctx, "j1")
        with first:
            assert first.held()
            with pytest.raises(state.LockBusy), second:
                pass
            assert first.held() and world.redis.get("tm:job:j1:publish-recovery") == first.token.encode()
        assert world.redis.exists("tm:job:j1:publish-recovery") == 0
        with second:
            assert second.held()

    def test_it_is_renewed_while_the_owner_works(self, world, ctx, monkeypatch):
        monkeypatch.setattr(state, "LEASE_TTL_S", 2)
        monkeypatch.setattr(state, "LEASE_RENEW_S", 0.2)
        with state.RecoveryLock(ctx, "j1") as lock:
            time.sleep(2.6)  # longer than the 2 s life: only renewing keeps it
            assert lock.held()

    def test_an_owner_whose_lock_expired_cannot_renew_or_free_the_next_owners(self, world, ctx, monkeypatch):
        monkeypatch.setattr(state, "LEASE_RENEW_S", 0.05)
        old, new = state.RecoveryLock(ctx, "j1"), state.RecoveryLock(ctx, "j1")
        old.acquire()
        world.redis.delete("tm:job:j1:publish-recovery")  # the old owner's life ran out
        assert not old.held()
        assert new.acquire()
        deadline = time.monotonic() + 5
        while not old.lost and time.monotonic() < deadline:
            time.sleep(0.05)
        assert old.lost and not old.held()  # its renewing noticed, and stopped
        old.release()
        assert new.held() and world.redis.get("tm:job:j1:publish-recovery") == new.token.encode()
        new.release()


def test_threads_asking_for_one_claim_get_it_once(world, ctx):
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(state.take_claim(ctx, "j1", "reduce")))
        for _ in range(16)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1
