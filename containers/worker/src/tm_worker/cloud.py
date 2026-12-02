"""Claim a staged job, run the pipeline, and publish its result."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import google.auth
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.cloud import firestore, storage
from requests import RequestException

from .inputs import MAX_UPLOAD_BYTES, InputError
from .once import run_once
from .publish import REQUIRED_FILES, check_run
from .settings import Settings
from .stages import StepFailed

log = logging.getLogger("tm_worker.cloud")
LEASE = timedelta(minutes=10)  # Cloud Run stops the task after 600 seconds.
RESULT_FILES = (*REQUIRED_FILES, "membership.csv", "metrics.json", "tuned_rules.json")
MAX_RESULT_BYTES = 256 * 1024 * 1024


class JobUnavailable(ValueError):
    """The job cannot be processed by this execution."""


@firestore.transactional
def claim(
    tx: firestore.Transaction, ref: firestore.DocumentReference, attempt: str, ends: datetime
) -> dict[str, Any] | None:
    doc = ref.get(transaction=tx).to_dict()
    now = datetime.now(UTC)
    if (
        not doc
        or doc.get("jobId") != ref.id
        or not isinstance(doc.get("expiresAt"), datetime)
        or doc["expiresAt"].tzinfo is None
        or now >= min(ends, doc["expiresAt"])
    ):
        raise JobUnavailable("Job missing or expired")
    if doc["state"] == "succeeded":
        return None
    if (
        not isinstance(doc.get("sourceName"), str)
        or not doc["sourceName"]
        or not isinstance(doc.get("rootCreatedAt"), datetime)
        or doc["rootCreatedAt"].tzinfo is None
    ):
        raise JobUnavailable("The job is missing its input or retention metadata")
    reclaimable = (
        doc["state"] == "running"
        and isinstance(doc.get("leaseUntil"), datetime)
        and doc["leaseUntil"].tzinfo is not None
        and doc["leaseUntil"] <= now
    )
    if not doc["inputsReady"] or (doc["state"] != "queued" and not reclaimable):
        raise JobUnavailable("Job is not available for this execution")
    lease_until = min(now + LEASE, doc["expiresAt"], ends)
    tx.update(
        ref,
        {
            "state": "running",
            "stage": "preparing",
            "attemptId": attempt,
            "leaseUntil": lease_until,
            "startedAt": doc.get("startedAt") or now,
        },
    )
    return {**doc, "leaseUntil": lease_until}


def require_lease(doc: dict[str, Any] | None, attempt: str, now: datetime) -> None:
    if (
        not doc
        or doc["state"] != "running"
        or doc.get("attemptId") != attempt
        or now >= min(doc["expiresAt"], doc["leaseUntil"])
    ):
        raise JobUnavailable("The job no longer belongs to this execution")


@firestore.transactional
def finish(
    tx: firestore.Transaction, ref: firestore.DocumentReference, attempt: str, fields: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    require_lease(ref.get(transaction=tx).to_dict(), attempt, now)
    tx.update(ref, {**fields, "finishedAt": now})


def stage_inputs(bucket: storage.Bucket, job: Path, source_name: str) -> dict[str, Any]:
    (job / "input").mkdir(parents=True)
    for name, dest, limit in (
        ("spec.json", job / "spec.json", 1024 * 1024),
        ("upload.csv", job / "input/upload.csv", MAX_UPLOAD_BYTES),
    ):
        blob = bucket.blob(f"jobs/{job.name}/input/{name}")
        blob.reload(timeout=15)
        if blob.size is None or not 0 < blob.size <= limit or not blob.generation:
            raise JobUnavailable("Invalid staged input")
        blob.download_to_filename(str(dest), if_generation_match=blob.generation, timeout=30)
    try:
        spec = json.loads((job / "spec.json").read_text())
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise JobUnavailable("Invalid staged spec") from exc
    if not isinstance(spec, dict) or spec.get("job_id") != job.name or spec.get("source_name") != source_name:
        raise JobUnavailable("Staged input does not match the accepted job")
    return spec


def sample_benchmark(settings: Settings, job: Path, spec: dict[str, Any]) -> Settings:
    columns = ["id", "name", "country"]
    mapping = [{"source_column": column, "target_column": column} for column in columns]
    # The API produces these bytes. Both tests use the shared Jev demo upload fixture.
    synthetic_csv = b"id,name,country\ndemo,Astral Orchard Demo 001,Canada\n"
    if (
        spec["source_name"] != "jev_demo"
        or spec.get("input_kind") != "single"
        or spec.get("mappings") != mapping
        or (spec.get("matching_method"), spec.get("fusion_method")) != ("jev", "jev")
        or (job / "input/upload.csv").read_bytes() != synthetic_csv
    ):
        raise JobUnavailable("The Jev job must use the built-in synthetic company")
    baseline = Path("/app/jev_demo")
    return replace(
        settings, baseline_data_dir=baseline / "data", baseline_mapping=baseline / "schema_mapping.csv"
    )


def cloud_jev_settings(settings: Settings, job: Path, spec: dict[str, Any]) -> Settings:
    # Older accepted samples have no benchmark field. Their input and request hash must still match.
    if "benchmark" not in spec:
        settings = sample_benchmark(settings, job, spec)
    elif spec["benchmark"] != "configured":
        raise JobUnavailable("Unknown Jev benchmark")
    version = os.getenv("TM_CLOUD_JEV_SECRET_VERSION", "")
    if not re.fullmatch(r"[1-9][0-9]*", version):
        raise StepFailed("jev_unavailable", "preparing", "Jev needs a numbered secret version")
    try:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        path = f"projects/{os.environ['TM_CLOUD_PROJECT']}/secrets/trustmerge-ms4-jev/versions/{version}"
        with AuthorizedSession(credentials) as session:
            response = session.get(f"https://secretmanager.googleapis.com/v1/{path}:access", timeout=10)
            response.raise_for_status()
            key = base64.b64decode(response.json()["payload"]["data"], validate=True).decode().strip()
        if not key or any(char.isspace() or not char.isprintable() for char in key):
            raise ValueError("Invalid key")
    except (GoogleAuthError, RequestException, KeyError, ValueError):
        raise StepFailed("jev_unavailable", "preparing", "The Jev key could not be loaded") from None
    os.environ["OPENROUTER_API_KEY"] = key
    return replace(settings, jev_enabled=True, jev_max_usd_per_run=min(settings.jev_max_usd_per_run, 0.25))


def publish(
    bucket: storage.Bucket,
    prefix: str,
    result: Path,
    source: str,
    created: datetime,
    *,
    stop_at: float | None = None,
) -> dict[str, str]:
    def upload_timeout() -> float:
        remaining = 30 if stop_at is None else min(30, stop_at - time.monotonic())
        if remaining <= 0:
            raise JobUnavailable("Publication deadline reached")
        return remaining

    check_run(result, result.name, source)
    files: dict[str, dict[str, str]] = {}
    size = 0
    for name in RESULT_FILES:
        path = result / name
        if not path.exists() and name not in REQUIRED_FILES:
            continue
        if path.is_symlink() or not path.is_file():
            raise JobUnavailable("Invalid result file")
        size += path.stat().st_size
        if size > MAX_RESULT_BYTES:
            raise JobUnavailable("Result exceeds the demo file limit")
        blob = bucket.blob(f"{prefix}/{name}")
        blob.custom_time = created
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            blob.upload_from_file(
                stream, if_generation_match=0, checksum="crc32c", timeout=upload_timeout(), retry=None
            )
        if not blob.generation:
            raise JobUnavailable("Storage did not confirm the result generation")
        files[name] = {"generation": str(blob.generation), "sha256": digest}
    manifest = bucket.blob(f"{prefix}/manifest.json")
    manifest.custom_time = created
    manifest.upload_from_string(
        json.dumps({"version": 1, "runId": result.name, "files": files}),
        content_type="application/json",
        checksum="crc32c",
        if_generation_match=0,
        timeout=upload_timeout(),
        retry=None,
    )
    if not manifest.generation:
        raise JobUnavailable("Storage did not confirm the manifest generation")
    return {
        "state": "succeeded",
        "stage": "done",
        "runId": result.name,
        "manifestPath": manifest.name,
        "manifestGeneration": str(manifest.generation),
    }


def execute(
    settings: Settings,
    db: firestore.Client,
    bucket: storage.Bucket,
    job_id: str,
    ends: datetime,
    *,
    task_start: float | None = None,
) -> None:
    deadline = (time.monotonic() if task_start is None else task_start) + 570
    ref = db.collection("jobs").document(job_id)
    attempt = uuid.uuid4().hex
    doc = claim(db.transaction(), ref, attempt, ends)
    if doc is None:
        return
    stage, code = "preparing", "ingestion_failed"
    try:
        with TemporaryDirectory(prefix="tm-job-") as scratch:
            job = Path(scratch) / job_id
            spec = stage_inputs(bucket, job, doc["sourceName"])
            if "jev" in (spec.get("matching_method"), spec.get("fusion_method")):
                settings = cloud_jev_settings(settings, job, spec)
            lease_seconds = (doc["leaseUntil"] - datetime.now(UTC)).total_seconds()
            deadline = min(deadline, time.monotonic() + lease_seconds)
            result = run_once(settings, job, stop_at=deadline - 120)
            stage, code = "publishing", "publish_failed"
            require_lease(ref.get().to_dict(), attempt, datetime.now(UTC))
            fields = publish(
                bucket,
                f"jobs/{job_id}/attempts/{attempt}",
                result,
                doc["sourceName"],
                doc["rootCreatedAt"],
                stop_at=deadline - 10,
            )
        finish(db.transaction(), ref, attempt, fields)
    except Exception as exc:
        if isinstance(exc, StepFailed):
            stage, code = exc.stage, exc.code
        elif isinstance(exc, InputError):
            code = exc.code
        log.warning("Cloud job failed before completion (%s)", code)
        finish(db.transaction(), ref, attempt, {"state": "failed", "errorCode": code, "stage": stage})
        raise


def run_cloud(settings: Settings, env: Mapping[str, str]) -> int:
    task_start = time.monotonic()
    try:
        job_id = env["TM_CLOUD_JOB_ID"]
        ends = datetime.fromisoformat(env["TM_DEMO_ENDS_AT"])
        if not re.fullmatch(r"[0-9a-f]{16}", job_id) or ends.tzinfo is None or ends <= datetime.now(UTC):
            raise JobUnavailable("Invalid job ID or demo deadline")
        db = firestore.Client(project=env["TM_CLOUD_PROJECT"], database=env["TM_CLOUD_DATABASE"])
        bucket = storage.Client(project=env["TM_CLOUD_PROJECT"]).bucket(env["TM_CLOUD_BUCKET"])
        execute(settings, db, bucket, job_id, ends, task_start=task_start)
    except (GoogleAPIError, GoogleAuthError, KeyError, ValueError, OSError, InputError, StepFailed) as exc:
        log.error(
            "Cloud job failed (%s)",
            exc.code if isinstance(exc, (InputError, StepFailed)) else type(exc).__name__,
        )
        return 1
    return 0
