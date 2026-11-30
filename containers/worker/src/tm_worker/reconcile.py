"""Reconcile: finds running jobs whose worker died, and fails them with `worker_lost`."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from redis.exceptions import RedisError

from .state import Ctx, chunk_step, fail_job, job_key, lease_key, ok_key, rq_id

log = logging.getLogger("tm_worker.reconcile")

INTERVAL_S = 30
QUEUED_GRACE_S = 60  # a queued job younger than this may not have been enqueued yet
MAX_JOBS = 1000  # the newest jobs only
# A step is alive if it holds a lease, or its RQ job waits in a queue. RQ's `started` is not enough: it stays
# set for about ten minutes after a worker is killed, and every step takes its lease first.
RQ_WAITING = {"queued", "deferred", "scheduled"}


def age_s(created_at: str | None, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat((created_at or "").replace("Z", "+00:00"))).total_seconds()
    except ValueError:
        return 0.0


def next_steps(ctx: Ctx, job_id: str, record: dict[str, str], now: datetime) -> list[str]:
    """The steps a job is waiting on: prepare, the chunks not yet succeeded, or reduce."""
    if record.get("state") == "queued":
        return ["prepare"] if age_s(record.get("created_at"), now) > QUEUED_GRACE_S else []
    if record.get("state") != "running":
        return []
    if "chunks_total" not in record:
        return ["prepare"]
    total = int(record["chunks_total"])
    done = {int(k) for k in ctx.redis.smembers(ok_key(job_id))}
    pending = [chunk_step(k) for k in range(total) if k not in done]
    return pending or ["reduce"]


def step_alive(ctx: Ctx, job_id: str, step: str) -> bool:
    if ctx.redis.exists(lease_key(job_id, step)):
        return True
    status = ctx.rq.hget(f"rq:job:{rq_id(job_id, step)}", "status")
    return status is not None and status.decode() in RQ_WAITING


class Reconciler:
    """Each pass looks at every unfinished job. A step dead on two passes in a row fails its job."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.dead: set[tuple[str, str]] = set()  # (job, step) seen dead on the last pass

    def run_pass(self, now: datetime | None = None) -> list[str]:
        """One pass. Returns the jobs it failed."""
        now = now or datetime.now(UTC)
        ctx = self.ctx
        job_ids = ctx.redis.zrevrange("tm:jobs", 0, MAX_JOBS - 1)
        pipe = ctx.redis.pipeline(transaction=False)
        for job_id in job_ids:
            pipe.hgetall(job_key(job_id))
        records = pipe.execute()
        dead_now: set[tuple[str, str]] = set()
        failed: list[str] = []
        for job_id, record in zip(job_ids, records, strict=True):
            for step in next_steps(ctx, job_id, record, now):
                if step_alive(ctx, job_id, step):
                    continue
                if (job_id, step) in self.dead:
                    if fail_job(ctx, job_id, "worker_lost"):
                        log.warning("job %s: %s has no lease and no queued job; it is lost", job_id, step)
                        failed.append(job_id)
                    break
                dead_now.add((job_id, step))
        self.dead = dead_now
        return failed


def reconcile_loop(ctx: Ctx, stop: threading.Event, interval_s: float = INTERVAL_S) -> None:
    """Run at start, then every interval, until `stop` is set. A Redis error is logged; the loop goes on."""
    reconciler = Reconciler(ctx)
    while True:
        try:
            reconciler.run_pass()
        except RedisError as exc:
            log.warning("reconcile: Redis error, will try again: %s", type(exc).__name__)
        except Exception:
            log.exception("reconcile: unexpected error, will try again")
        if stop.wait(interval_s):
            return
