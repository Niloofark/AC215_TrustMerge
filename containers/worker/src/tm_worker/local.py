"""`tm-worker submit-local`: start a job without the API, the way the API would."""

from __future__ import annotations

import csv
import json
import secrets
import shutil
from datetime import UTC, datetime
from pathlib import Path

from .settings import Settings
from .state import JOBS_KEY, Ctx, job_key, utc_now
from .tasks import enqueue_prepare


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
    tmp = settings.jobs_dir / f".tmp-{job_id}"
    (tmp / "input").mkdir(parents=True)
    shutil.copyfile(upload, tmp / "input" / "upload.csv")
    (tmp / "spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    tmp.rename(settings.jobs_dir / job_id)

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
    ctx.redis.hset(job_key(job_id), mapping=record)
    ctx.redis.zadd(JOBS_KEY, {job_id: stamp})
    enqueue_prepare(ctx, job_id)
    ctx.redis.hset(job_key(job_id), "enqueued_at", utc_now())
    return job_id
