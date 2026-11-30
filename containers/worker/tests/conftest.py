"""Shared fixtures: a real redis-server of the test run, on a free port in a temporary folder."""

from __future__ import annotations

import shutil
import socket
import subprocess
import time
from collections.abc import Iterator

import pytest
from redis import Redis
from redis.exceptions import RedisError


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RedisServer:
    """A redis-server on a free port, in its own folder. It can be killed and restarted on the same files."""

    def __init__(self, folder, *, appendonly: bool):
        self.folder, self.appendonly, self.port = folder, appendonly, free_port()
        self.url = f"redis://127.0.0.1:{self.port}/0"
        self.proc: subprocess.Popen | None = None

    def start(self) -> RedisServer:
        binary = shutil.which("redis-server")
        if binary is None:
            pytest.fail("redis-server is not installed: run these tests in the worker dev container")
        args = [
            binary,
            "--port",
            str(self.port),
            "--bind",
            "127.0.0.1",
            "--dir",
            str(self.folder),
            "--save",
            "",
        ]
        args += (
            ["--appendonly", "yes", "--appendfsync", "everysec"]
            if self.appendonly
            else ["--appendonly", "no"]
        )
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                if Redis.from_url(self.url).ping():
                    return self
            except (OSError, RedisError):
                time.sleep(0.1)
        pytest.fail("redis-server did not start")

    def kill(self) -> None:
        """SIGKILL: no chance to save anything."""
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)


@pytest.fixture
def redis_server(tmp_path) -> Iterator[RedisServer]:
    """A Redis of the test's own, with an append-only file (as Compose runs it), not yet started."""
    server = RedisServer(tmp_path / "redis", appendonly=True)
    server.folder.mkdir()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="session")
def redis_url(tmp_path_factory) -> Iterator[str]:
    server = RedisServer(tmp_path_factory.mktemp("redis"), appendonly=False).start()
    try:
        yield server.url
    finally:
        server.stop()


@pytest.fixture
def redis(redis_url) -> Iterator[Redis]:
    """A client (bytes in and out, as RQ needs) on a Redis that is empty for the test."""
    conn = Redis.from_url(redis_url)
    conn.flushall()
    yield conn
    conn.flushall()
    conn.close()


@pytest.fixture
def world(tmp_path, redis_url, redis, monkeypatch):
    """Folders and settings for running jobs against the fake stage tools (tests/fake_stages)."""
    from jobkit import build_world

    from tm_worker import stages

    w = build_world(tmp_path, redis_url, redis)
    for name, value in w.env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/secret/creds.json")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", 0)
    monkeypatch.setattr(stages, "KILL_GRACE_S", 1)
    return w


@pytest.fixture(autouse=True)
def no_rq_pubsub(monkeypatch):
    """RQ's pub/sub thread can stall a burst worker's teardown for 60 s; the tests never send it commands."""
    from rq.worker.base import BaseWorker

    monkeypatch.setattr(BaseWorker, "subscribe", lambda self: None)
    monkeypatch.setattr(BaseWorker, "unsubscribe", lambda self: None)
