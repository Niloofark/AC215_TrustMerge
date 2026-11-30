"""The API's side of a job's state: Redis records (`tm:job:*`, `tm:jobs`, `tm:idem:*`) and the job folder."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from redis import Redis

from .models import ChunkProgress, JobError, JobPage, JobState, JobStatus

logger = logging.getLogger("trustmerge.api")

JOBS_KEY = "tm:jobs"
IDEMPOTENCY_TTL_S = 86400
SCHEMA_VERSION = "1"
CHUNK_STATES = ("queued", "running", "succeeded", "failed", "skipped")
STATE_BATCH = 500

# Creates the key and the job together or not at all: the key is set only if nobody has it.
# KEYS: idempotency key, job hash, jobs index, pending keys. ARGV: key value, ttl, score, job id, fields.
CREATE_LUA = """
if redis.call('SET', KEYS[1], ARGV[1], 'NX', 'EX', ARGV[2]) then
    redis.call('HSET', KEYS[2], unpack(ARGV, 5))
    redis.call('ZADD', KEYS[3], ARGV[3], ARGV[4])
    redis.call('SADD', KEYS[4], KEYS[1])
    return 1
end
return 0
"""

# One failed parent gets one retry child even when callers use different idempotency keys.
CREATE_RETRY_LUA = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return ''
end
local winner = redis.call('GET', KEYS[4])
if winner then
    redis.call('SET', KEYS[1], cjson.encode({hash=ARGV[1], job_id=winner}), 'EX', ARGV[2])
    local ready = 'tm:job:' .. winner .. ':files_ready'
    if redis.call('EXISTS', ready) == 0 then
        redis.call('SADD', 'tm:job:' .. winner .. ':pending_idempotency', KEYS[1])
    end
    return winner
end
redis.call('SET', KEYS[4], ARGV[4])
redis.call('SET', KEYS[1], cjson.encode({hash=ARGV[1], job_id=ARGV[4]}), 'EX', ARGV[2])
redis.call('HSET', KEYS[2], unpack(ARGV, 5))
redis.call('ZADD', KEYS[3], ARGV[3], ARGV[4])
redis.call('SADD', KEYS[5], KEYS[1])
return ARGV[4]
"""

MARK_FILES_READY_LUA = """
redis.call('SET', KEYS[1], '1')
redis.call('DEL', KEYS[2])
"""

DISCARD_RETRY_LUA = """
local idempotency_keys = redis.call('SMEMBERS', KEYS[6])
for _, key in ipairs(idempotency_keys) do
    redis.call('DEL', key)
end
redis.call('DEL', KEYS[1], KEYS[2], KEYS[3], KEYS[6], KEYS[7])
redis.call('ZREM', KEYS[4], ARGV[1])
if redis.call('GET', KEYS[5]) == ARGV[1] then
    redis.call('DEL', KEYS[5])
end
"""


def job_key(job_id: str) -> str:
    return f"tm:job:{job_id}"


def chunks_key(job_id: str) -> str:
    return f"tm:job:{job_id}:chunks"


def idem_key(key: str) -> str:
    return f"tm:idem:{key}"


def retry_key(job_id: str) -> str:
    return f"tm:job:{job_id}:retry"


def pending_idempotency_key(job_id: str) -> str:
    return f"tm:job:{job_id}:pending_idempotency"


def files_ready_key(job_id: str) -> str:
    return f"tm:job:{job_id}:files_ready"


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _decode(mapping: dict[Any, Any]) -> dict[str, str]:
    return {_text(k): _text(v) for k, v in mapping.items()}


@dataclass(frozen=True)
class IdempotencyEntry:
    request_hash: str
    job_id: str


def chunk_progress(record: dict[str, str], chunks: dict[str, str]) -> ChunkProgress:
    counts = dict.fromkeys(CHUNK_STATES, 0)
    for raw in chunks.values():
        try:
            state = json.loads(raw).get("state")
        except (ValueError, AttributeError):
            continue
        if state in counts:
            counts[state] += 1
    return ChunkProgress(total=int(record.get("chunks_total") or 0), **counts)


def to_status(record: dict[str, str], chunks: dict[str, str]) -> JobStatus:
    """The API's view of a job from its Redis hash and chunk hash (all strings)."""
    error = None
    if record.get("state") == "failed" and record.get("error_code"):
        error = JobError(code=record["error_code"], message=(record.get("error_message") or "")[:500])
    return JobStatus(
        job_id=record["job_id"],
        input_kind=record["input_kind"],
        source_name=record["source_name"],
        filename=record.get("filename"),
        n_rows=int(record["n_rows"]),
        matching_method=record["matching_method"],
        fusion_method=record["fusion_method"],
        state=record["state"],
        stage=record["stage"],
        chunks=chunk_progress(record, chunks),
        created_at=record["created_at"],
        started_at=record.get("started_at"),
        finished_at=record.get("finished_at"),
        run_id=record.get("run_id") if record.get("state") == "succeeded" else None,
        retry_of=record.get("retry_of"),
        error=error,
    )


class JobStore:
    def __init__(self, redis: Redis):
        self.redis = redis
        self._create = redis.register_script(CREATE_LUA)
        self._create_retry = redis.register_script(CREATE_RETRY_LUA)
        self._mark_files_ready = redis.register_script(MARK_FILES_READY_LUA)
        self._discard_retry = redis.register_script(DISCARD_RETRY_LUA)

    def lookup_idempotency(self, key: str) -> IdempotencyEntry | None:
        raw = self.redis.get(idem_key(key))
        if raw is None:
            return None
        try:
            entry = json.loads(raw)
            return IdempotencyEntry(request_hash=entry["hash"], job_id=entry["job_id"])
        except (ValueError, KeyError, TypeError):
            logger.warning("ignoring an unreadable idempotency entry")
            return None

    def create(self, key: str, request_hash: str, record: dict[str, str], score: float) -> bool:
        """Create the job hash, its index entry and the idempotency key together. False: the key exists."""
        job_id = record["job_id"]
        fields = [item for pair in record.items() for item in pair]
        value = json.dumps({"hash": request_hash, "job_id": job_id})
        created = self._create(
            keys=[idem_key(key), job_key(job_id), JOBS_KEY, pending_idempotency_key(job_id)],
            args=[value, IDEMPOTENCY_TTL_S, score, job_id, *fields],
        )
        return created == 1

    def create_retry(
        self, key: str, request_hash: str, parent_id: str, record: dict[str, str], score: float
    ) -> str | None:
        """Return the parent's retry child, or None when the idempotency key already exists."""
        job_id = record["job_id"]
        fields = [item for pair in record.items() for item in pair]
        winner = self._create_retry(
            keys=[
                idem_key(key),
                job_key(job_id),
                JOBS_KEY,
                retry_key(parent_id),
                pending_idempotency_key(job_id),
            ],
            args=[request_hash, IDEMPOTENCY_TTL_S, score, job_id, *fields],
        )
        return _text(winner) if winner else None

    def files_ready(self, job_id: str) -> bool:
        return bool(self.redis.exists(files_ready_key(job_id)))

    def mark_files_ready(self, job_id: str) -> None:
        self._mark_files_ready(
            keys=[files_ready_key(job_id), pending_idempotency_key(job_id)],
            args=[],
        )

    def discard(self, key: str, job_id: str, retry_of: str | None = None) -> None:
        """Remove what `create` made, in one step so a replay never sees a key without its job."""
        if retry_of:
            self._discard_retry(
                keys=[
                    idem_key(key),
                    job_key(job_id),
                    chunks_key(job_id),
                    JOBS_KEY,
                    retry_key(retry_of),
                    pending_idempotency_key(job_id),
                    files_ready_key(job_id),
                ],
                args=[job_id],
            )
            return
        pipe = self.redis.pipeline(transaction=True)
        pipe.delete(
            idem_key(key),
            job_key(job_id),
            chunks_key(job_id),
            pending_idempotency_key(job_id),
            files_ready_key(job_id),
        )
        pipe.zrem(JOBS_KEY, job_id)
        pipe.execute()

    def record(self, job_id: str) -> dict[str, str] | None:
        found = _decode(self.redis.hgetall(job_key(job_id)))
        return found or None

    def mark_enqueued(self, job_id: str, when: str) -> None:
        self.redis.hset(job_key(job_id), "enqueued_at", when)

    def status(self, job_id: str) -> JobStatus | None:
        pipe = self.redis.pipeline(transaction=False)
        pipe.hgetall(job_key(job_id))
        pipe.hgetall(chunks_key(job_id))
        record, chunks = (_decode(r) for r in pipe.execute())
        return to_status(record, chunks) if record else None

    def statuses(self, job_ids: Iterable[str]) -> list[JobStatus]:
        """Statuses in the order given; a missing or unreadable job is skipped."""
        ids = list(job_ids)
        pipe = self.redis.pipeline(transaction=False)
        for job_id in ids:
            pipe.hgetall(job_key(job_id))
            pipe.hgetall(chunks_key(job_id))
        replies = [_decode(r) for r in pipe.execute()]
        found = []
        for job_id, record, chunks in zip(ids, replies[0::2], replies[1::2], strict=True):
            if not record:
                continue
            try:
                found.append(to_status(record, chunks))
            except (ValidationError, KeyError, ValueError):
                logger.warning("skipping job %s: its record is not readable", job_id)
        return found

    def page(self, limit: int, offset: int, state: JobState | None) -> JobPage:
        """Jobs newest first. With a state, the ids are filtered first, so the total counts matching jobs."""
        if state is None:
            ids = [_text(i) for i in self.redis.zrevrange(JOBS_KEY, offset, offset + limit - 1)]
            return JobPage(items=self.statuses(ids), total=self.redis.zcard(JOBS_KEY))
        matching: list[str] = []
        newest_first = [_text(i) for i in self.redis.zrevrange(JOBS_KEY, 0, -1)]
        for start in range(0, len(newest_first), STATE_BATCH):
            batch = newest_first[start : start + STATE_BATCH]
            pipe = self.redis.pipeline(transaction=False)
            for job_id in batch:
                pipe.hget(job_key(job_id), "state")
            matching += [j for j, s in zip(batch, pipe.execute(), strict=True) if s and _text(s) == state]
        return JobPage(items=self.statuses(matching[offset : offset + limit]), total=len(matching))


def write_job_folder(jobs_dir: Path, job_id: str, spec: dict[str, Any], csv_bytes: bytes) -> Path:
    """Write spec.json and input/upload.csv into a temporary folder, then rename it to <jobs_dir>/<job_id>."""
    jobs_dir.mkdir(parents=True, exist_ok=True)
    tmp = jobs_dir / f".tmp-{job_id}"
    final = jobs_dir / job_id
    try:
        (tmp / "input").mkdir(parents=True)
        (tmp / "input" / "upload.csv").write_bytes(csv_bytes)
        (tmp / "spec.json").write_text(json.dumps(spec, indent=2) + "\n")
        tmp.rename(final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


def job_folder(jobs_dir: Path, job_id: str) -> Path:
    return jobs_dir / job_id
