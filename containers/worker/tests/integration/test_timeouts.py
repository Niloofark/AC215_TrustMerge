"""Stage timeouts: the whole process group dies, whatever stops the step."""

from __future__ import annotations

import json
import sys
import time

import pytest
from jobkit import pid_is_gone

from tm_worker import stages, tasks
from tm_worker.stages import StepFailed


def gone_within(pids: list[int], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if all(pid_is_gone(p) for p in pids):
            return True
        time.sleep(0.05)
    return all(pid_is_gone(p) for p in pids)


def pids_of(world) -> list[int]:
    return json.loads((world.control / "pids.json").read_text())


class TestStageTimeout:
    def test_a_stage_with_a_sleeping_child_is_stopped_and_both_processes_are_gone(self, world, monkeypatch):
        monkeypatch.setenv("TM_TIMEOUT_CHUNK_S", "2")
        job_id = world.make_job(rows=5)
        world.set_control(child=["match"])  # the stage starts a child, then both sleep
        tasks.prepare(job_id)
        started = time.monotonic()
        with pytest.raises(StepFailed):
            tasks.match_chunk(job_id, 0)
        assert time.monotonic() - started < 6
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "stage_timeout",
            "matching",
        )
        assert world.chunks(job_id)[0]["state"] == "failed"
        assert world.chunks(job_id)[0]["error_code"] == "stage_timeout"
        leader, child = pids_of(world)
        assert leader != child and gone_within([leader, child], 3)
        assert world.redis.exists(f"tm:job:{job_id}:lease:chunk-000") == 0  # the lease is released too

    def test_a_stage_that_ignores_sigterm_is_killed_after_the_grace_time(self, world, monkeypatch):
        monkeypatch.setenv("TM_TIMEOUT_CHUNK_S", "1")
        job_id = world.make_job(rows=5)
        world.set_control(child=["match"], ignore_term=["match"])
        tasks.prepare(job_id)
        started = time.monotonic()
        with pytest.raises(StepFailed):
            tasks.match_chunk(job_id, 0)
        took = time.monotonic() - started
        assert 1 + stages.KILL_GRACE_S - 0.1 <= took < 10  # it waited the grace time, then killed it
        assert gone_within(pids_of(world), 3)
        assert world.record(job_id)["error_code"] == "stage_timeout"

    def test_ingestion_over_its_time_fails_prepare_with_stage_timeout(self, world, monkeypatch):
        monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", 1199)  # prepare's 1200 s leaves 1 s
        job_id = world.make_job(rows=5)
        world.set_control(sleep={"ingestion": 20})
        world.work()
        record = world.record(job_id)
        assert (record["error_code"], record["stage"]) == ("stage_timeout", "preparing")
        assert world.calls("match") == []

    def test_the_whole_step_shares_one_budget(self, world, monkeypatch):
        monkeypatch.setenv("TM_TIMEOUT_REDUCE_S", "2")  # merge 1.2 s, then fusion 1.2 s: over 2 s together
        job_id = world.make_job(rows=450)
        world.set_control(sleep={"merge": 1.2, "fusion": 1.2})
        world.work()
        record = world.record(job_id)
        assert (record["error_code"], record["stage"]) == ("stage_timeout", "fusing")

    def test_rqs_own_timeout_also_kills_the_process_group(self, world, monkeypatch):
        monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", -30)  # the stage's own limit is far away
        monkeypatch.setenv("TM_TIMEOUT_CHUNK_S", "1")  # RQ stops the chunk after 1 s
        job_id = world.make_job(rows=5)
        world.set_control(child=["match"])
        started = time.monotonic()
        world.work()
        assert time.monotonic() - started < 15
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "stage_timeout",
            "matching",
        )
        assert gone_within(pids_of(world), 3)
        assert world.redis.exists(f"tm:job:{job_id}:lease:chunk-000") == 0


class TestRunnerSweep:
    def test_a_child_left_behind_by_a_finished_stage_is_killed(self, tmp_path):
        code = (
            "import subprocess, sys; "
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); print(p.pid)"
        )
        log = tmp_path / "x.log"
        stages.run_stage(stages.MATCH, [sys.executable, "-c", code], {}, 20, log)
        pid = int(next(line for line in log.read_text().splitlines() if line.strip().isdigit()))
        assert gone_within([pid], 3)

    def test_an_exception_while_waiting_still_kills_the_group(self, tmp_path, monkeypatch):
        log = tmp_path / "x.log"
        spawned: list[int] = []
        real_wait = stages.subprocess.Popen.wait

        def wait_then_raise(self, timeout=None):
            if not spawned:
                spawned.append(self.pid)
                raise KeyboardInterrupt  # what a stop request looks like
            return real_wait(self, timeout)

        monkeypatch.setattr(stages.subprocess.Popen, "wait", wait_then_raise)
        with pytest.raises(KeyboardInterrupt):
            stages.run_stage(
                stages.MATCH, [sys.executable, "-c", "import time; time.sleep(120)"], {}, 60, log
            )
        assert gone_within(spawned, 3)
