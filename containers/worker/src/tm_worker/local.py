"""`tm-worker submit-local`: start a job without the API, the way the API would."""

from __future__ import annotations

import csv
import json
import secrets
import shutil
from datetime import UTC, datetime
from pathlib import Path

from .settings import Settings
from .state import JOBS_KEY, Ctx, Lease, fail_job, job_key, lease_key, utc_now
from .tasks import enqueue_prepare, rq_id

READY_MARKER = ".submit-local-ready"
RECOVERY_GRACE_S = 60


class SubmitError(Exception):
    """The files do not make a job."""


def read_mapping(mapping_csv: Path) -> tuple[str, list[dict[str, str]]]:
    """The source's name and its confirmed column mappings, from a schema_mapping.csv-style file."""
    with mapping_csv.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    names = {r.get("source_dataset", "") for r in rows}
    if len(names) != 1 or "" in names:
        raise SubmitError("the mapping CSV must hold the rows of exactly one source_dataset")
    mappings = [{"source_column": r["source_column"], "target_column": r["target_column"]} for r in rows]
    return names.pop(), mappings


def submit_local(
    ctx: Ctx, upload: Path, mapping_csv: Path, matching: str = "splink", fusion: str = "tuned"
) -> str:
    """Write the job folder, the job hash and the `tm:jobs` entry, queue `prepare`, and return the job ID."""
    source, mappings = read_mapping(mapping_csv)
    with upload.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise SubmitError("the upload is empty")
        n_rows = sum(1 for _ in reader)
    if n_rows == 0:
        raise SubmitError("the upload has no data rows")
    job_id = secrets.token_hex(8)
    created = utc_now()
    settings: Settings = ctx.settings

    spec = {
        "job_id": job_id,
        "input_kind": "batch",
        "source_name": source,
        "mappings": mappings,
        "matching_method": matching,
        "fusion_method": fusion,
        "filename": upload.name,
        "n_rows": n_rows,
        "n_columns": len(header),
        "created_at": created,
        "retry_of": None,
    }
    record = {
        "job_id": job_id,
        "schema_version": "1",
        "input_kind": "batch",
        "source_name": source,
        "filename": upload.name,
        "n_rows": str(n_rows),
        "matching_method": matching,
        "fusion_method": fusion,
        "state": "queued",
        "stage": "queued",
        "created_at": created,
    }
    stamp = datetime.fromisoformat(created.replace("Z", "+00:00")).replace(tzinfo=UTC).timestamp()
    tmp = settings.jobs_dir / f".tmp-{job_id}"
    final = settings.jobs_dir / job_id
    pipe = ctx.redis.pipeline(transaction=True)
    pipe.hset(job_key(job_id), mapping=record)
    pipe.zadd(JOBS_KEY, {job_id: stamp})
    pipe.execute()
    ready = False
    try:
        with Lease(ctx, job_id, "submit-local"):
            (tmp / "input").mkdir(parents=True)
            shutil.copyfile(upload, tmp / "input" / "upload.csv")
            (tmp / "spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
            (tmp / READY_MARKER).write_text(job_id, encoding="utf-8")
            ready = True
            tmp.rename(final)
            enqueue_prepare(ctx, job_id)
            ctx.redis.hset(job_key(job_id), "enqueued_at", utc_now())
            (final / READY_MARKER).unlink()
    except Exception:
        if not ready:
            shutil.rmtree(tmp, ignore_errors=True)
            pipe = ctx.redis.pipeline(transaction=True)
            pipe.delete(job_key(job_id))
            pipe.zrem(JOBS_KEY, job_id)
            pipe.execute()
        raise
    return job_id


def recover_submission(ctx: Ctx, job_id: str, record: dict[str, str], now: datetime) -> str | None:
    """Finish or remove a local submission after its uploader is proven dead."""
    if record.get("state") != "queued":
        return None
    try:
        created = datetime.fromisoformat(record["created_at"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    if (now - created).total_seconds() <= RECOVERY_GRACE_S:
        return None
    tmp = ctx.settings.jobs_dir / f".tmp-{job_id}"
    final = ctx.settings.jobs_dir / job_id
    marker = next((path for path in (final / READY_MARKER, tmp / READY_MARKER) if path.is_file()), None)
    if marker is None:
        if tmp.exists() and fail_job(ctx, job_id, "worker_lost"):
            shutil.rmtree(tmp, ignore_errors=True)
            return "failed"
        return None
    if not final.exists():
        tmp.rename(final)
    if not ctx.rq.exists(f"rq:job:{rq_id(job_id, 'prepare')}"):
        enqueue_prepare(ctx, job_id)
    ctx.redis.hset(job_key(job_id), "enqueued_at", utc_now())
    (final / READY_MARKER).unlink(missing_ok=True)
    return "recovered"


def has_submission_artifacts(ctx: Ctx, job_id: str) -> bool:
    jobs = ctx.settings.jobs_dir
    return (jobs / f".tmp-{job_id}").exists() or (jobs / job_id / READY_MARKER).is_file()


def is_submitting(ctx: Ctx, job_id: str) -> bool:
    """A local submission is under way: its lease is live, or it left a temp folder or a ready marker."""
    return bool(ctx.redis.exists(lease_key(job_id, "submit-local"))) or has_submission_artifacts(ctx, job_id)
