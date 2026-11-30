"""The job queue: a lazy Redis client, the RQ enqueue call and the worker's capability report."""

from __future__ import annotations

import json
import threading
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Worker
from rq.job import Job
from rq.serializers import JSONSerializer

CAPABILITIES_KEY = "tm:capabilities"  # written by each worker at start
REDIS_TIMEOUT_S = 1
QUEUE_HIGH = "tm-high"  # prepare and reduce; the chunks use tm-default
PREPARE_TIMEOUT_S = 1200
RESULT_TTL_S = 86400
FAILURE_TTL_S = 604800
# What a Redis call can raise when the queue is down, slow or misconfigured.
QUEUE_ERRORS = (RedisError, OSError)


class RedisHandle:
    """Creates the Redis client on first use, so the API starts without Redis."""

    def __init__(self, url: str):
        self._url = url
        self._client: Redis | None = None
        self._lock = threading.Lock()

    def get(self) -> Redis:
        with self._lock:
            if self._client is None:
                try:
                    self._client = Redis.from_url(
                        self._url, socket_connect_timeout=REDIS_TIMEOUT_S, socket_timeout=REDIS_TIMEOUT_S
                    )
                except ValueError as exc:
                    raise RedisError("TM_REDIS_URL is not a valid Redis URL") from exc
            return self._client


def prepare_job_id(job_id: str) -> str:
    return f"{job_id}-prepare"


def enqueue_prepare(redis: Redis, job_id: str) -> None:
    Queue(QUEUE_HIGH, connection=redis, serializer=JSONSerializer).enqueue(
        "tm_worker.tasks.prepare",
        args=[job_id],
        job_id=prepare_job_id(job_id),
        job_timeout=PREPARE_TIMEOUT_S,
        result_ttl=RESULT_TTL_S,
        failure_ttl=FAILURE_TTL_S,
    )


def prepare_in_rq(redis: Redis, job_id: str) -> bool:
    return bool(Job.exists(prepare_job_id(job_id), connection=redis))


def read_queue(handle: RedisHandle) -> tuple[bool, int, dict[str, Any]]:
    """Whether Redis answers PING, how many RQ workers are alive, and what the workers reported at start."""
    try:
        redis = handle.get()
        redis.ping()
        workers = len(Worker.all(connection=redis))  # every RQ worker in this Redis DB, not only ours
        raw = redis.get(CAPABILITIES_KEY)
    except QUEUE_ERRORS:
        return False, 0, {}
    try:
        reported = json.loads(raw) if raw else {}
    except ValueError:
        reported = {}
    return True, workers, reported if isinstance(reported, dict) else {}
