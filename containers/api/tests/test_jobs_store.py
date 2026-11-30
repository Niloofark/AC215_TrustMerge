"""The job store against a real redis-server: one key makes one job, a failed write leaves nothing behind."""

import contextlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import jsonschema
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from rq import Queue
from rq.serializers import JSONSerializer

from conftest import (
    SHARED,
    RedisServer,
    code_of,
    hash_of,
    make_csv,
    post_batch,
    post_single,
    queued,
    start_fake_worker,
)
from trustmerge_api.jobs import routes
from trustmerge_api.main import create_app

KEY = "key-0123456789"


def job_keys(redis: Redis) -> list[str]:
    """Every job-state key (not the worker's or RQ's) in this Redis."""
    return sorted(k.decode() for pattern in ("tm:job:*", "tm:idem:*", "tm:jobs") for k in redis.keys(pattern))


class TestOneKeyOneJob:
    def test_16_threads_with_the_same_key_make_one_job_and_all_get_it_back(
        self, jobs_client, jobs_settings, redis
    ):
        data = make_csv(50)
        barrier = threading.Barrier(16)

        def post(_: int):
            barrier.wait()
            return post_batch(jobs_client, data=data)

        with ThreadPoolExecutor(16) as pool:
            replies = list(pool.map(post, range(16)))

        assert sorted(r.status_code for r in replies) == [200] * 15 + [201]
        assert len({r.json()["job_id"] for r in replies}) == 1
        job_id = replies[0].json()["job_id"]
        assert redis.zcard("tm:jobs") == 1 and [p.name for p in jobs_settings.jobs_dir.iterdir()] == [job_id]
        assert f"{job_id}-prepare" in queued(redis)

    def test_16_threads_with_16_keys_make_16_jobs(self, jobs_client, redis):
        with ThreadPoolExecutor(16) as pool:
            replies = list(pool.map(lambda n: post_batch(jobs_client, key=f"key-many-{n:08d}"), range(16)))
        assert {r.status_code for r in replies} == {201}
        assert len({r.json()["job_id"] for r in replies}) == 16 and redis.zcard("tm:jobs") == 16

    def test_the_key_and_the_job_appear_together(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        assert redis.exists(f"tm:idem:{KEY}") and redis.exists(f"tm:job:{job_id}")
        assert 0 < redis.ttl(f"tm:idem:{KEY}") <= 86400


class TestAFailedWrite:
    def test_a_file_that_cannot_be_written_leaves_no_key_no_job_and_no_index_entry(
        self, jobs_settings, redis, worker_up, tmp_path
    ):
        blocker = tmp_path / "not-a-folder"
        blocker.write_text("a file where the jobs folder should be")
        client = TestClient(
            create_app(replace(jobs_settings, jobs_dir=blocker)), raise_server_exceptions=False
        )
        reply = post_batch(client)
        assert reply.status_code == 500
        assert job_keys(redis) == []
        assert queued(redis) == []

    def test_the_same_request_works_once_the_folder_is_fixed(self, jobs_settings, redis, worker_up, tmp_path):
        blocker = tmp_path / "later-a-folder"
        blocker.write_text("x")
        broken = TestClient(
            create_app(replace(jobs_settings, jobs_dir=blocker)), raise_server_exceptions=False
        )
        assert post_batch(broken).status_code == 500
        fixed = TestClient(create_app(jobs_settings))
        assert post_batch(fixed).status_code == 201

    def test_a_failed_write_removes_the_temporary_folder(self, jobs_settings, redis, worker_up, monkeypatch):
        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr("trustmerge_api.jobs.store.Path.rename", boom)
        client = TestClient(create_app(jobs_settings), raise_server_exceptions=False)
        assert post_batch(client).status_code == 500
        assert list(jobs_settings.jobs_dir.iterdir()) == []
        assert job_keys(redis) == []


class TestEnqueueFailureAndReplay:
    def fail_once(self, monkeypatch) -> list[str]:
        calls: list[str] = []
        real = routes.enqueue_prepare

        def flaky(redis, job_id):
            calls.append(job_id)
            if len(calls) == 1:
                raise RedisConnectionError("the queue dropped the call")
            real(redis, job_id)

        monkeypatch.setattr(routes, "enqueue_prepare", flaky)
        return calls

    def test_an_enqueue_that_raises_then_a_replay_enqueues_prepare_once(
        self, jobs_client, redis, monkeypatch
    ):
        calls = self.fail_once(monkeypatch)
        first = post_batch(jobs_client)
        assert code_of(first) == (503, "queue_unavailable")
        job_id = calls[0]
        assert "enqueued_at" not in hash_of(redis, job_id) and queued(redis) == []

        replay = post_batch(jobs_client)
        assert replay.status_code == 200 and replay.json()["job_id"] == job_id
        assert queued(redis) == [f"{job_id}-prepare"] and "enqueued_at" in hash_of(redis, job_id)

        post_batch(jobs_client)
        post_batch(jobs_client)
        assert queued(redis) == [f"{job_id}-prepare"] and calls == [job_id, job_id]

    def test_a_replay_enqueues_only_while_the_job_is_queued(self, jobs_client, redis, monkeypatch):
        calls = self.fail_once(monkeypatch)
        post_batch(jobs_client)
        job_id = calls[0]
        redis.hset(f"tm:job:{job_id}", "state", "running")
        replay = post_batch(jobs_client)
        assert replay.status_code == 200 and replay.json()["state"] == "running"
        assert queued(redis) == [] and calls == [job_id]

    def test_a_replay_waits_while_the_first_request_is_still_writing_the_folder(
        self, jobs_client, jobs_settings, redis, monkeypatch
    ):
        entered, release = threading.Event(), threading.Event()
        real = routes.write_job_folder

        def slow(*args, **kwargs):
            entered.set()
            release.wait(10)
            return real(*args, **kwargs)

        monkeypatch.setattr(routes, "write_job_folder", slow)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(post_batch, jobs_client)
            assert entered.wait(10)
            replay = pool.submit(post_batch, jobs_client)
            time.sleep(0.05)
            assert not replay.done() and queued(redis) == []
            release.set()
            assert first.result(10).status_code == 201
            repeated = replay.result(10)
        assert repeated.status_code == 200
        assert queued(redis) == [f"{repeated.json()['job_id']}-prepare"]

    def test_a_retry_waiter_replaces_a_child_whose_folder_write_fails(
        self, jobs_client, jobs_settings, redis, monkeypatch
    ):
        parent = post_batch(jobs_client).json()["job_id"]
        redis.hset(
            f"tm:job:{parent}",
            mapping={"state": "failed", "stage": "matching", "error_code": "matching_failed"},
        )
        entered, release = threading.Event(), threading.Event()
        real = routes.write_job_folder

        def fail_first_retry(*args, **kwargs):
            if kwargs.get("spec", args[2] if len(args) > 2 else {}).get("retry_of") and not entered.is_set():
                entered.set()
                release.wait(10)
                raise OSError("disk full")
            return real(*args, **kwargs)

        monkeypatch.setattr(routes, "write_job_folder", fail_first_retry)
        retry_url = f"/api/jobs/{parent}/retry"
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(jobs_client.post, retry_url, headers={"Idempotency-Key": "key-retry-first1"})
            assert entered.wait(10)
            failed_child = redis.get(f"tm:job:{parent}:retry").decode()
            second = pool.submit(jobs_client.post, retry_url, headers={"Idempotency-Key": "key-retry-second"})
            for _ in range(100):
                if redis.exists("tm:idem:key-retry-second"):
                    break
                time.sleep(0.01)
            assert redis.exists("tm:idem:key-retry-second") and not second.done()
            release.set()
            assert first.result(10).status_code == 500
            recovered = second.result(10)

        assert recovered.status_code == 201
        recovered_id = recovered.json()["job_id"]
        assert recovered_id != failed_child
        assert not redis.exists(f"tm:job:{failed_child}")
        assert not (jobs_settings.jobs_dir / failed_child).exists()
        assert (jobs_settings.jobs_dir / recovered_id / "spec.json").is_file()
        assert queued(redis).count(f"{recovered_id}-prepare") == 1

    def test_a_replay_after_the_job_was_enqueued_enqueues_nothing(self, jobs_client, redis):
        post_batch(jobs_client)
        Queue("tm-high", connection=redis, serializer=JSONSerializer).empty()
        assert post_batch(jobs_client).status_code == 200
        assert queued(redis) == []  # `enqueued_at` is set, so the reconcile loop owns it from here

    def test_a_replay_marks_an_existing_rq_job_as_enqueued(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        redis.hdel(f"tm:job:{job_id}", "enqueued_at")
        assert queued(redis) == [f"{job_id}-prepare"]

        replay = post_batch(jobs_client)

        assert replay.status_code == 200
        assert "enqueued_at" in hash_of(redis, job_id)
        assert queued(redis) == [f"{job_id}-prepare"]


class TestDurability:
    def test_a_job_survives_a_redis_restart_on_the_same_append_only_file(
        self, jobs_settings, persistent_redis: RedisServer
    ):
        redis = persistent_redis.client()
        start_fake_worker(redis)
        settings = replace(jobs_settings, redis_url=persistent_redis.url)
        client = TestClient(create_app(settings))
        created = post_batch(client)
        job_id = created.json()["job_id"]
        redis.hset(
            f"tm:job:{job_id}",
            mapping={
                "state": "running",
                "stage": "matching",
                "started_at": "2026-11-30T14:05:11Z",
                "chunks_total": "2",
            },
        )
        redis.hset(f"tm:job:{job_id}:chunks", "0", json.dumps({"state": "succeeded", "rows": 10}))
        before = client.get(f"/api/jobs/{job_id}").json()
        assert before["state"] == "running" and before["chunks"]["succeeded"] == 1

        with contextlib.suppress(RedisError):
            redis.shutdown()  # the server closes the connection as it goes down
        assert persistent_redis.proc.wait(10) == 0
        persistent_redis.stop()
        persistent_redis.start()

        again = TestClient(create_app(settings))
        assert again.get(f"/api/jobs/{job_id}").json() == before
        assert post_batch(again).json()["job_id"] == job_id  # the key survived too
        assert f"{job_id}-prepare" in queued(persistent_redis.client())


class TestTheRecordFormat:
    def test_every_record_validates_against_the_shared_schema_through_a_job_life(self, jobs_client, redis):
        schema = json.loads((SHARED / "job_record.schema.json").read_text())
        checker = jsonschema.FormatChecker()
        batch = post_batch(jobs_client).json()["job_id"]
        single = post_single(jobs_client).json()["job_id"]
        for job_id in (batch, single):
            jsonschema.validate(hash_of(redis, job_id), schema, format_checker=checker)
        redis.hset(
            f"tm:job:{batch}",
            mapping={
                "state": "failed",
                "stage": "merging",
                "error_code": "merge_failed",
                "error_message": "x",
            },
        )
        retry = jobs_client.post(
            f"/api/jobs/{batch}/retry", headers={"Idempotency-Key": "key-retry-0123456"}
        ).json()
        jsonschema.validate(hash_of(redis, retry["job_id"]), schema, format_checker=checker)

    def test_the_record_holds_only_strings(self, jobs_client, redis):
        job_id = post_batch(jobs_client).json()["job_id"]
        assert all(isinstance(v, str) for v in hash_of(redis, job_id).values())
