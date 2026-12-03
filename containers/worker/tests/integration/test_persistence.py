"""Redis keeps the queue and the job records through a crash and a restart (append-only file)."""

from __future__ import annotations

import contextlib
import re
import threading
import time
from pathlib import Path

import pytest
from jobkit import build_world
from redis import Redis
from redis.exceptions import RedisError

COMPOSE = Path(__file__).resolve().parents[4] / "docker-compose.yml"


def test_compose_runs_redis_with_the_settings_these_tests_use():
    text = COMPOSE.read_text()
    assert re.search(
        r'command: \["redis-server", "--appendonly", "yes", "--appendfsync", "everysec", "--save", ""\]', text
    )


@pytest.fixture
def stack(redis_server, tmp_path, monkeypatch):
    """A job world on a Redis of its own, started with the append-only file."""
    from tm_worker import stages

    redis_server.start()
    root = tmp_path / "w"
    root.mkdir()
    world = build_world(root, redis_server.url, Redis.from_url(redis_server.url))
    for name, value in world.env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", 0)
    return world, redis_server


def reconnect(world, server) -> None:
    world.redis = Redis.from_url(server.url)


def test_a_queued_job_survives_a_killed_redis_and_then_runs(stack):
    world, server = stack
    job_id = world.make_job(rows=5)
    time.sleep(1.5)  # one fsync interval
    server.kill()
    server.start()
    reconnect(world, server)
    assert world.record(job_id)["state"] == "queued"  # the job hash
    assert world.rq_job(f"{job_id}-prepare").func_name == "tm_worker.tasks.prepare"  # the RQ job
    assert world.queue("tm-high").job_ids == [f"{job_id}-prepare"]
    assert world.redis.zscore("tm:jobs", job_id) is not None
    world.work()
    assert world.record(job_id)["state"] == "succeeded"


def test_a_queued_job_survives_a_graceful_shutdown(stack):
    world, server = stack
    job_id = world.make_job(rows=5)
    with contextlib.suppress(RedisError):
        world.redis.shutdown()  # the server closes the connection as it exits
    server.proc.wait(timeout=10)
    server.start()
    reconnect(world, server)
    assert world.record(job_id)["state"] == "queued"
    assert world.queue("tm-high").job_ids == [f"{job_id}-prepare"]
    world.work()
    assert world.record(job_id)["state"] == "succeeded"


def test_a_job_in_flight_keeps_its_progress_through_a_restart(stack):
    world, server = stack
    job_id = world.make_job(rows=450)
    from tm_worker import tasks

    tasks.prepare(job_id)  # chunks queued, none run yet
    time.sleep(1.5)
    server.kill()
    server.start()
    reconnect(world, server)
    assert world.record(job_id)["chunks_total"] == "3"
    assert {v["state"] for v in world.chunks(job_id).values()} == {"queued"}
    assert sorted(world.queue("tm-default").job_ids) == [f"{job_id}-chunk-00{k}" for k in range(3)]
    world.work()
    assert world.record(job_id)["state"] == "succeeded"


def test_the_workers_redis_client_waits_out_a_restart(stack):
    from tm_worker.settings import load_settings
    from tm_worker.state import Ctx

    _, server = stack
    with Ctx(load_settings({"TM_REDIS_URL": server.url})) as ctx:
        ctx.redis.set("a", "1")
        time.sleep(1.2)  # one fsync interval
        server.kill()
        threading.Timer(1.0, server.start).start()  # Redis is down for a second or so
        assert ctx.redis.get("a") == "1"  # the client retried until it was back
