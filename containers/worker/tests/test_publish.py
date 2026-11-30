"""Publishing: the checks, the one rename, the guards and the cleanup."""

from __future__ import annotations

import errno
import json
import os
import threading
from pathlib import Path

import pytest

from tm_worker import publish, state, tasks
from tm_worker.reconcile import Reconciler
from tm_worker.settings import load_settings
from tm_worker.stages import StepFailed
from tm_worker.state import Ctx, fail_job, publish_key


def run_id_for(world, job_id: str) -> str:
    return tasks.run_id_of(world.record(job_id)["created_at"], job_id)


def make_run(folder: Path, **meta: object) -> Path:
    """Write a run folder with real fusion metadata."""
    folder.mkdir()
    for name in publish.REQUIRED_FILES:
        (folder / name).write_text("x")
    (folder / "run.json").write_text(json.dumps({"method": "Fusion tuned", "added_source": "acme", **meta}))
    return folder


def stage_publish(world, *, chunk_copy: bool = False) -> tuple[str, str]:
    """A running job at the publish step, its run staged and marker written, as a dead worker leaves it."""
    job_id = world.make_job(rows=5, enqueue=False)
    source = world.record(job_id)["source_name"]
    run_id = run_id_for(world, job_id)
    world.redis.hset(
        f"tm:job:{job_id}", mapping={"state": "running", "stage": "publishing", "chunks_total": "1"}
    )
    world.redis.sadd(f"tm:job:{job_id}:ok", "0")
    job = world.jobs / job_id
    (job / "staging").mkdir()
    make_run(job / "staging" / run_id, run_id=run_id, added_source=source)
    publish.write_marker(job, run_id, source)
    if chunk_copy:
        (job / "chunks" / "000" / "normalized").mkdir(parents=True)
    return job_id, run_id


class TestChecks:
    def test_an_incomplete_staging_folder_fails_with_publish_failed_and_nothing_is_published(self, world):
        job_id = world.make_job(rows=5)
        world.set_control(skip=["fusion"])  # fusion exits 0 but writes no run
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "publish_failed",
            "publishing",
        )
        assert not world.app_runs.exists()

    @pytest.mark.parametrize("missing", ["fused.csv", "candidates.csv", "run.json"])
    def test_each_required_file_is_checked(self, tmp_path, missing):
        run = make_run(tmp_path / "r1")
        (run / missing).unlink()
        with pytest.raises(StepFailed, match=missing) as caught:
            publish.check_run(run, "r1", "acme")
        assert (caught.value.code, caught.value.stage) == ("publish_failed", "publishing")

    def test_a_run_json_that_names_another_run_fails(self, world):
        job_id = world.make_job(rows=5)
        world.set_control(run_id="upload-19990101-000000-deadbeef")
        world.work()
        assert world.record(job_id)["error_code"] == "publish_failed"
        assert not world.app_runs.exists()

    def test_a_run_json_for_another_source_fails(self, tmp_path):
        run = make_run(tmp_path / "r1", added_source="someone_else")
        with pytest.raises(StepFailed, match="someone_else"):
            publish.check_run(run, "r1", "acme")

    def test_a_run_json_with_no_added_source_fails(self, tmp_path):
        run = make_run(tmp_path / "r1")
        (run / "run.json").write_text("{}")
        with pytest.raises(StepFailed, match="adds None"):
            publish.check_run(run, "r1", "acme")

    def test_an_unreadable_run_json_fails(self, tmp_path):
        run = make_run(tmp_path / "r1")
        (run / "run.json").write_text("not json")
        with pytest.raises(StepFailed, match="cannot be read"):
            publish.check_run(run, "r1", "acme")

    def test_a_run_json_that_is_not_an_object_fails(self, tmp_path):
        run = make_run(tmp_path / "r1")
        (run / "run.json").write_text("[1, 2]")
        with pytest.raises(StepFailed, match="cannot be read"):
            publish.check_run(run, "r1", "acme")

    def test_a_run_json_without_a_run_id_fails(self, tmp_path):
        with pytest.raises(StepFailed, match="says None"):
            publish.check_run(make_run(tmp_path / "r1"), "r1", "acme")

    def test_a_good_run_names_its_run_id(self, tmp_path):
        publish.check_run(make_run(tmp_path / "r2", run_id="r2"), "r2", "acme")


class TestConflict:
    @pytest.mark.parametrize("folder", ["app_runs", "runs"])
    def test_an_existing_run_with_the_same_id_fails_with_publish_conflict_and_is_not_touched(
        self, world, folder
    ):
        job_id = world.make_job(rows=5)
        existing = world.root / folder / run_id_for(world, job_id)
        existing.mkdir(parents=True)
        (existing / "run.json").write_text('{"keep": "me"}')
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "publish_conflict",
            "publishing",
        )
        assert [p.name for p in existing.iterdir()] == ["run.json"]
        assert (existing / "run.json").read_text() == '{"keep": "me"}'
        assert (world.jobs / job_id / "staging" / run_id_for(world, job_id)).is_dir()  # kept for a look

    def test_check_free_looks_in_every_folder_it_is_given(self, tmp_path):
        (tmp_path / "a" / "r1").mkdir(parents=True)
        (tmp_path / "b").mkdir()
        publish.check_free("r2", tmp_path / "a", tmp_path / "b")
        with pytest.raises(StepFailed) as caught:
            publish.check_free("r1", tmp_path / "b", tmp_path / "a")
        assert caught.value.code == "publish_conflict"


class TestRename:
    def test_the_run_moves_in_one_rename_into_the_apps_folder(self, world, monkeypatch):
        calls = []
        real = os.rename

        def spy(src, dst):
            calls.append((Path(src), Path(dst)))
            real(src, dst)

        monkeypatch.setattr(publish.os, "rename", spy)
        job_id = world.make_job(rows=5)
        world.work()
        run_id = run_id_for(world, job_id)
        assert calls == [(world.jobs / job_id / "staging" / run_id, world.app_runs / run_id)]
        assert world.record(job_id)["state"] == "succeeded"

    def test_a_failed_rename_is_publish_failed(self, world, monkeypatch):
        def refuse(src, dst):
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr(publish.os, "rename", refuse)
        job_id = world.make_job(rows=5)
        world.work()
        assert (world.record(job_id)["error_code"], world.record(job_id)["stage"]) == (
            "publish_failed",
            "publishing",
        )
        assert not any(world.app_runs.glob("*")) if world.app_runs.exists() else True

    def test_the_job_fails_if_it_has_failed_right_before_the_rename_and_nothing_is_published(
        self, world, monkeypatch
    ):
        real = publish.check_free

        def check_then_lose_the_job(run_id, *folders):
            real(run_id, *folders)
            with Ctx(load_settings()) as ctx:
                fail_job(ctx, job_id, "worker_lost")  # reconcile gave up on the job at the last moment

        monkeypatch.setattr(publish, "check_free", check_then_lose_the_job)
        job_id = world.make_job(rows=5)
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"]) == ("failed", "worker_lost")
        assert not world.app_runs.exists() or not any(world.app_runs.iterdir())
        assert (world.jobs / job_id / "staging" / run_id_for(world, job_id)).is_dir()

    def test_success_is_written_only_after_the_rename(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        seen = []
        real = publish.rename_into

        def spy(*args):
            seen.append(world.record(job_id)["state"])
            return real(*args)

        monkeypatch.setattr(publish, "rename_into", spy)
        world.work()
        assert seen == ["running"] and world.record(job_id)["state"] == "succeeded"

    def test_failure_cannot_win_after_publish_is_reserved(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        real = publish.rename_into
        failures = []

        def fail_between_reservation_and_rename(*args):
            with Ctx(load_settings()) as ctx:
                failures.append(fail_job(ctx, job_id, "worker_lost"))
            return real(*args)

        monkeypatch.setattr(publish, "rename_into", fail_between_reservation_and_rename)
        world.work()
        assert failures == [False]
        assert world.record(job_id)["state"] == "succeeded"
        assert world.redis.exists(publish_key(job_id)) == 0

    def test_reconcile_finishes_a_crash_after_rename(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        real = tasks.succeed_job

        def crash_before_success(*args):
            raise ConnectionError("worker stopped after rename")

        monkeypatch.setattr(tasks, "succeed_job", crash_before_success)
        world.work()
        run_id = run_id_for(world, job_id)
        assert world.record(job_id)["state"] == "running"
        assert (world.app_runs / run_id).is_dir()
        assert world.redis.get(publish_key(job_id)).decode() == run_id

        monkeypatch.setattr(tasks, "succeed_job", real)
        with Ctx(load_settings()) as ctx:
            reconciler = Reconciler(ctx)
            assert reconciler.run_pass() == []
            assert reconciler.run_pass() == []
        assert world.record(job_id)["state"] == "succeeded"
        assert world.redis.exists(publish_key(job_id)) == 0

    def test_reconcile_does_not_touch_a_publish_with_a_live_reduce_lease(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        real = tasks.succeed_job

        def pause_after_rename(*args):
            raise ConnectionError("publisher paused")

        monkeypatch.setattr(tasks, "succeed_job", pause_after_rename)
        world.work()
        run_id = run_id_for(world, job_id)
        world.redis.set(f"tm:job:{job_id}:lease:reduce", "live", ex=30)
        marker = (world.jobs / job_id / publish.MARKER).read_bytes()
        reservation = world.redis.get(publish_key(job_id))
        with Ctx(load_settings()) as ctx:
            reconciler = Reconciler(ctx)
            assert reconciler.run_pass() == [] and reconciler.run_pass() == []
        assert (world.jobs / job_id / publish.MARKER).read_bytes() == marker
        assert world.redis.get(publish_key(job_id)) == reservation
        assert (world.app_runs / run_id).is_dir()
        assert world.record(job_id)["state"] == "running"
        monkeypatch.setattr(tasks, "succeed_job", real)

    def test_two_reconcilers_cannot_abort_the_same_publish_recovery(self, world):
        job_id, _run_id = stage_publish(world)
        assert world.redis.exists(publish_key(job_id)) == 0
        reconcilers = []
        contexts = []
        for _ in range(2):
            ctx = Ctx(load_settings())
            contexts.append(ctx)
            reconciler = Reconciler(ctx)
            assert reconciler.run_pass() == []
            reconcilers.append(reconciler)
        barrier = threading.Barrier(2)
        results = []

        def recover(reconciler):
            barrier.wait()
            results.append(reconciler.run_pass())

        threads = [threading.Thread(target=recover, args=(reconciler,)) for reconciler in reconcilers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        for ctx in contexts:
            ctx.close()
        assert all(not thread.is_alive() for thread in threads)
        assert results == [[], []]
        assert world.record(job_id)["state"] == "succeeded"
        assert "error_code" not in world.record(job_id)

    def test_reconcile_clears_the_marker_a_crash_left_after_cleanup(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        real_clear = publish.clear_marker
        monkeypatch.setattr(
            publish, "clear_marker", lambda job: (_ for _ in ()).throw(ConnectionError("dead"))
        )
        world.work()
        job = world.jobs / job_id
        assert world.record(job_id)["state"] == "succeeded"
        assert (job / publish.MARKER).is_file()
        assert not list(job.glob("chunks/*/normalized"))  # cleanup ran first
        monkeypatch.setattr(publish, "clear_marker", real_clear)
        with Ctx(load_settings()) as ctx:
            assert Reconciler(ctx).run_pass() == []
        assert not (job / publish.MARKER).exists()

    @pytest.mark.parametrize("pause", ["before_the_check", "right_before_the_rename"])
    def test_a_recoverer_whose_lock_expired_changes_nothing_while_another_one_publishes(
        self, world, monkeypatch, pause
    ):
        job_id, run_id = stage_publish(world)
        lock_key = state.publish_recovery_key(job_id)
        b_renamed, a_done = threading.Event(), threading.Event()
        calls, results, paused = [], [], []
        real_check, real_succeed = publish.check_run, state.succeed_job
        real_rename = publish.rename_into

        def run_b():
            with Ctx(load_settings()) as ctx_b:
                results.append(publish.recover_commit(ctx_b, job_id, world.record(job_id)))

        def spy_rename(*args):
            calls.append((threading.current_thread().name, "rename_into"))
            return real_rename(*args)

        def spy_succeed(*args):
            calls.append((threading.current_thread().name, "succeed_job"))
            if threading.current_thread().name == "B":
                b_renamed.set()  # B has renamed the run, and stops just before it writes success
                a_done.wait(10)
            return real_succeed(*args)

        def pause_a(*args):
            if threading.current_thread().name != "MainThread" or paused:
                return real_check(*args)
            paused.append(1)
            if pause == "right_before_the_rename":
                real_check(*args)
            world.redis.delete(lock_key)  # A's lock expires while A is paused
            thread_b.start()
            assert b_renamed.wait(10)
            if pause == "before_the_check":
                real_check(*args)  # the files are gone: this raises, and A turns to abort

        thread_b = threading.Thread(target=run_b, name="B")
        monkeypatch.setattr(publish, "check_run", pause_a)
        monkeypatch.setattr(publish, "rename_into", spy_rename)
        monkeypatch.setattr(state, "succeed_job", spy_succeed)
        with Ctx(load_settings()) as ctx_a:
            a_result = publish.recover_commit(ctx_a, job_id, world.record(job_id))
        a_done.set()
        thread_b.join(10)
        assert a_result is False and results == [True]
        assert [name for who, name in calls if who == "MainThread"] == []  # A never renamed or wrote success
        record = world.record(job_id)
        assert (record["state"], record["run_id"]) == ("succeeded", run_id)
        assert "error_code" not in record
        assert world.redis.exists(publish_key(job_id)) == 0
        assert sorted(p.name for p in (world.app_runs / run_id).iterdir()) == sorted(publish.REQUIRED_FILES)
        assert not (world.jobs / job_id / "staging" / run_id).exists()

    def test_a_rename_loser_that_finds_the_run_published_adopts_it(self, world, monkeypatch):
        job_id, run_id = stage_publish(world)
        real_check, moved = publish.check_run, []

        def other_worker_renames_after_the_check(staged, *args):
            real_check(staged, *args)
            if staged.parent.name == "staging" and not moved:
                moved.append(1)
                world.app_runs.mkdir(exist_ok=True)
                os.rename(staged, world.app_runs / run_id)  # the live reduce worker got there first

        monkeypatch.setattr(publish, "check_run", other_worker_renames_after_the_check)
        with Ctx(load_settings()) as ctx:
            assert publish.recover_commit(ctx, job_id, world.record(job_id)) is True
        record = world.record(job_id)
        assert (record["state"], record["run_id"]) == ("succeeded", run_id)
        assert "error_code" not in record and not (world.jobs / job_id / publish.MARKER).exists()
        assert (world.app_runs / run_id / "fused.csv").is_file()

    def test_a_run_published_by_a_stale_holder_during_the_check_is_adopted_not_aborted(
        self, world, monkeypatch
    ):
        job_id, run_id = stage_publish(world)
        real_check, aborts, moved = publish.check_run, [], []
        real_abort = state.abort_publish

        def stale_holder_renames_first(staged, *args):
            if staged.parent.name == "staging" and not moved:
                moved.append(1)
                world.app_runs.mkdir(exist_ok=True)
                os.rename(staged, world.app_runs / run_id)  # published while we were about to check it
            return real_check(staged, *args)

        def spy_abort(*args, **kwargs):
            aborts.append(args)
            return real_abort(*args, **kwargs)

        monkeypatch.setattr(publish, "check_run", stale_holder_renames_first)
        monkeypatch.setattr(state, "abort_publish", spy_abort)
        with Ctx(load_settings()) as ctx:
            assert publish.recover_commit(ctx, job_id, world.record(job_id)) is True
        record = world.record(job_id)
        assert (record["state"], record["run_id"]) == ("succeeded", run_id)
        assert "error_code" not in record and aborts == []
        assert (world.app_runs / run_id / "fused.csv").is_file()
        assert not (world.jobs / job_id / publish.MARKER).exists()

    def test_a_recoverer_that_lost_its_lock_cannot_abort_a_publish_whose_check_failed(
        self, world, monkeypatch
    ):
        job_id, run_id = stage_publish(world)
        real_check, other_owner = publish.check_run, "someone-else"

        def lose_the_lock_and_break_the_run(staged, *args):
            if staged.parent.name == "staging":
                world.redis.set(state.publish_recovery_key(job_id), other_owner, ex=30)
                (staged / "fused.csv").unlink()  # a real failure, not a lost race
            return real_check(staged, *args)

        monkeypatch.setattr(publish, "check_run", lose_the_lock_and_break_the_run)
        with Ctx(load_settings()) as ctx:
            assert publish.recover_commit(ctx, job_id, world.record(job_id)) is False
        record = world.record(job_id)
        assert record["state"] == "running" and "error_code" not in record
        assert world.redis.get(publish_key(job_id)).decode() == run_id  # the owner's to settle
        assert world.redis.get(state.publish_recovery_key(job_id)).decode() == other_owner

    def test_the_reduce_adopts_a_run_another_worker_already_published(self, world, monkeypatch):
        real = publish.rename_into

        def other_worker_wins(staged, app_runs, run_id):
            real(staged, app_runs, run_id)  # the recoverer's rename
            return real(staged, app_runs, run_id)  # ours: the staging folder is gone

        monkeypatch.setattr(publish, "rename_into", other_worker_wins)
        job_id = world.make_job(rows=5)
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["run_id"]) == ("succeeded", run_id_for(world, job_id))
        assert "error_code" not in record
        assert (world.app_runs / run_id_for(world, job_id) / "fused.csv").is_file()
        assert not (world.jobs / job_id / publish.MARKER).exists()

    def test_the_marker_stays_until_the_live_workers_cleanup_is_done(self, world, monkeypatch):
        job_id = world.make_job(rows=5)
        real_cleanup, crashed = publish.cleanup_job, []

        def crash_once(*args):
            if not crashed:
                crashed.append(1)
                raise ConnectionError("worker stopped during cleanup")
            return real_cleanup(*args)

        monkeypatch.setattr(publish, "cleanup_job", crash_once)
        world.work()
        job = world.jobs / job_id
        assert world.record(job_id)["state"] == "succeeded"
        assert (job / publish.MARKER).is_file() and list(job.glob("chunks/*/normalized"))
        with Ctx(load_settings()) as ctx:
            assert Reconciler(ctx).run_pass() == []
        assert not (job / publish.MARKER).exists() and not list(job.glob("chunks/*/normalized"))

    def test_the_marker_stays_until_a_recoverers_cleanup_is_done(self, world, monkeypatch):
        job_id, _run_id = stage_publish(world, chunk_copy=True)
        job = world.jobs / job_id
        real_cleanup, crashed = publish.cleanup_job, []

        def crash_once(*args):
            if not crashed:
                crashed.append(1)
                raise ConnectionError("reconciler stopped during cleanup")
            return real_cleanup(*args)

        monkeypatch.setattr(publish, "cleanup_job", crash_once)
        with Ctx(load_settings()) as ctx:
            with pytest.raises(ConnectionError):
                publish.recover_commit(ctx, job_id, world.record(job_id))
            assert world.record(job_id)["state"] == "succeeded"
            assert (job / publish.MARKER).is_file() and (job / "chunks" / "000" / "normalized").is_dir()
            assert world.redis.exists(state.publish_recovery_key(job_id)) == 0  # the lock was let go
            assert publish.recover_commit(ctx, job_id, world.record(job_id)) is True
        assert not (job / publish.MARKER).exists() and not (job / "chunks" / "000" / "normalized").exists()

    def test_reconcile_fails_a_reserved_publish_with_no_marker(self, world):
        job_id = world.make_job(rows=5, enqueue=False)
        world.redis.hset(f"tm:job:{job_id}", mapping={"state": "running", "stage": "publishing"})
        run_id = run_id_for(world, job_id)
        world.redis.set(publish_key(job_id), run_id)
        with Ctx(load_settings()) as ctx:
            reconciler = Reconciler(ctx)
            assert reconciler.run_pass() == []
            assert world.record(job_id)["state"] == "running"
            assert reconciler.run_pass() == []
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == (
            "failed",
            "publish_failed",
            "publishing",
        )
        assert world.redis.exists(publish_key(job_id)) == 0


class TestCleanup:
    def test_only_the_upload_pairs_models_go(self, tmp_path):
        job = tmp_path / "job"
        for k in (0, 1):
            (job / "chunks" / f"00{k}" / "normalized").mkdir(parents=True)
            (job / "chunks" / f"00{k}" / "matching").mkdir()
            pairs = {
                "acme__forbes": {"key": f"abc{k}", "loaded": False},
                "dbpedia__forbes": {"key": "shared", "loaded": True},
            }
            (job / "chunks" / f"00{k}" / "matching" / "score.json").write_text(
                json.dumps({"model_store": {"path": "x", "pairs": pairs}})
            )
        store = tmp_path / "store"
        for pair, key in [
            ("acme__forbes", "abc0"),
            ("acme__forbes", "abc1"),
            ("acme__forbes", "other"),
            ("dbpedia__forbes", "shared"),
        ]:
            (store / pair / key).mkdir(parents=True)
            (store / pair / key / "model.json").write_text("{}")
        publish.cleanup_job(job, store, "acme")
        assert sorted(p.parent.name + "/" + p.name for p in store.glob("*/*")) == [
            "acme__forbes/other",  # another job's model for the same pair name stays
            "dbpedia__forbes/shared",
        ]
        assert not list(job.glob("chunks/*/normalized"))

    def test_a_model_key_that_could_leave_the_store_is_never_deleted(self, tmp_path):
        job = tmp_path / "job"
        (job / "chunks" / "000" / "matching").mkdir(parents=True)
        victim = tmp_path / "victim"
        victim.mkdir()
        (victim / "keep.txt").write_text("x")
        (job / "chunks" / "000" / "matching" / "score.json").write_text(
            json.dumps(
                {"model_store": {"pairs": {"acme__forbes": {"key": "../../victim"}, "../x": {"key": "k"}}}}
            )
        )
        (tmp_path / "store").mkdir()
        publish.cleanup_job(job, tmp_path / "store", "acme")
        assert (victim / "keep.txt").exists()

    def test_running_it_twice_is_harmless(self, tmp_path):
        job = tmp_path / "job"
        (job / "chunks" / "000" / "normalized").mkdir(parents=True)
        (job / "chunks" / "000" / "matching").mkdir()
        (job / "chunks" / "000" / "matching" / "score.json").write_text(
            json.dumps({"model_store": {"pairs": {"acme__forbes": {"key": "abc0"}}}})
        )
        (tmp_path / "store" / "acme__forbes" / "abc0").mkdir(parents=True)
        for _ in range(2):
            publish.cleanup_job(job, tmp_path / "store", "acme")
        assert not list(job.glob("chunks/*/normalized")) and not list((tmp_path / "store").glob("*"))

    def test_a_missing_or_broken_score_json_is_skipped(self, tmp_path):
        job = tmp_path / "job"
        (job / "chunks" / "000" / "matching").mkdir(parents=True)
        (job / "chunks" / "000" / "matching" / "score.json").write_text("not json")
        (job / "chunks" / "001" / "matching").mkdir(parents=True)
        publish.cleanup_job(job, tmp_path / "store", "acme")
