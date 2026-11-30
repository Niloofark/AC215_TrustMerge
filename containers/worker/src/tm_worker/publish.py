"""Publish a finished run: check it, then move it into the app's folder in one rename."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from .stages import StepFailed

if TYPE_CHECKING:
    from .state import Ctx, RecoveryLock

log = logging.getLogger("tm_worker.publish")

REQUIRED_FILES = ("fused.csv", "candidates.csv", "run.json")
PUBLISH_STAGE = "publishing"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
MARKER = "publish.json"


def check_run(staging_run: Path, run_id: str, source: str) -> None:
    """Check required files and verify that run.json belongs to this upload."""
    missing = [name for name in REQUIRED_FILES if not (staging_run / name).is_file()]
    if missing:
        raise StepFailed("publish_failed", PUBLISH_STAGE, f"fusion wrote no {', '.join(missing)}")
    try:
        meta = json.loads((staging_run / "run.json").read_text(encoding="utf-8"))
        added, named = meta.get("added_source"), meta.get("run_id")
    except (OSError, ValueError, AttributeError):
        raise StepFailed("publish_failed", PUBLISH_STAGE, "run.json cannot be read") from None
    if added != source:
        raise StepFailed("publish_failed", PUBLISH_STAGE, f"run.json adds {added!r}, not {source!r}")
    if named != run_id:
        raise StepFailed("publish_failed", PUBLISH_STAGE, f"run.json says {named!r}, not {run_id!r}")


def check_free(run_id: str, *folders: Path) -> None:
    """Refuse when a run with this ID exists in any of the folders: a published run is never overwritten."""
    for folder in folders:
        if (folder / run_id).exists():
            raise StepFailed("publish_conflict", PUBLISH_STAGE, f"{run_id} already exists in {folder.name}")


def rename_into(staging_run: Path, app_runs: Path, run_id: str) -> Path:
    """Move the run into the app's folder. The two are on one filesystem, so the rename is atomic."""
    app_runs.mkdir(parents=True, exist_ok=True)
    dest = app_runs / run_id
    try:
        os.rename(staging_run, dest)
    except OSError as exc:
        raise StepFailed("publish_failed", PUBLISH_STAGE, f"rename failed: {exc.strerror}") from None
    return dest


def write_marker(job: Path, run_id: str, source: str) -> Path:
    """Durably record the run that reconcile may need to finish publishing."""
    marker = job / MARKER
    tmp = job / f".{MARKER}.tmp"
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump({"run_id": run_id, "source": source}, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, marker)
    directory = os.open(job, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return marker


def read_marker(job: Path) -> tuple[str, str]:
    try:
        marker = json.loads((job / MARKER).read_text(encoding="utf-8"))
        run_id, source = marker["run_id"], marker["source"]
        if not isinstance(run_id, str) or not isinstance(source, str):
            raise TypeError
        return run_id, source
    except (OSError, ValueError, KeyError, TypeError):
        raise StepFailed("publish_failed", PUBLISH_STAGE, "publish marker cannot be read") from None


def clear_marker(job: Path) -> None:
    (job / MARKER).unlink(missing_ok=True)


def has_pending_commit(ctx: Ctx, job_id: str, record: dict[str, str]) -> bool:
    from .state import publish_key

    job = ctx.settings.jobs_dir / job_id
    return record.get("state") == "running" and (
        (job / MARKER).is_file() or bool(ctx.redis.get(publish_key(job_id)))
    )


def already_published(staged: Path, app_runs: Path, run_id: str, source: str) -> bool:
    """True if the run is already in the app's folder and valid, and its staging copy is gone."""
    published = app_runs / run_id
    if staged.exists() or not published.is_dir():
        return False
    try:
        check_run(published, run_id, source)
    except StepFailed:
        return False
    return True


def recover_commit(ctx: Ctx, job_id: str, record: dict[str, str]) -> bool:
    """Finish a marked publish after the reduce worker stopped."""
    from .state import LockBusy, RecoveryLock, publish_key

    job = ctx.settings.jobs_dir / job_id
    state = record.get("state")
    if state not in {"running", "succeeded"}:
        return False
    if state == "succeeded" and not (job / MARKER).is_file():
        return False
    if state == "running" and not ((job / MARKER).is_file() or ctx.redis.get(publish_key(job_id))):
        return False
    try:
        with RecoveryLock(ctx, job_id) as lock:
            return finish_commit(ctx, job_id, lock)
    except LockBusy:
        return False


def finish_commit(ctx: Ctx, job_id: str, lock: RecoveryLock) -> bool:
    """The work of `recover_commit`, done while `lock` is held."""
    from .state import abort_publish, fail_job, job_key, publish_key, reserve_publish, succeed_job

    job = ctx.settings.jobs_dir / job_id
    try:
        record = ctx.redis.hgetall(job_key(job_id))
        run_id, source = read_marker(job)
        if source != record.get("source_name"):
            raise StepFailed("publish_failed", PUBLISH_STAGE, "publish marker names another source")
        if record.get("state") == "succeeded":
            if record.get("run_id") != run_id:
                return False
            check_run(ctx.settings.app_runs_dir / run_id, run_id, source)
            cleanup_job(job, ctx.settings.model_store, source)
            clear_marker(job)
            return True
        if record.get("state") != "running":
            return False
        if not reserve_publish(ctx, job_id, run_id):
            return False
        staged = job / "staging" / run_id
        published = ctx.settings.app_runs_dir / run_id
        if staged.is_dir() and not published.exists():
            try:
                check_run(staged, run_id, source)
                if not lock.held():
                    return False  # another recoverer owns the publish now
                rename_into(staged, ctx.settings.app_runs_dir, run_id)
            except StepFailed:
                if not already_published(staged, ctx.settings.app_runs_dir, run_id, source):
                    raise
                if not lock.held():
                    return False  # it published the run, and the job is its to finish
        elif published.is_dir() and not staged.exists():
            check_run(published, run_id, source)
        else:
            raise StepFailed("publish_failed", PUBLISH_STAGE, "publish folders are missing or ambiguous")
        if not succeed_job(ctx, job_id, run_id):
            return False
        cleanup_job(job, ctx.settings.model_store, source)
        clear_marker(job)
        return True
    except StepFailed:
        reserved = ctx.redis.get(publish_key(job_id))
        if reserved:
            return abort_publish(ctx, job_id, reserved, lock=lock)
        return fail_job(ctx, job_id, "publish_failed", PUBLISH_STAGE)


def cleanup_job(job: Path, model_store: Path, source: str) -> None:
    """After a publish: drop the chunks' normalized copies and the upload pairs' saved models."""
    for folder in job.glob("chunks/*/normalized"):
        shutil.rmtree(folder, ignore_errors=True)
    for score in job.glob("chunks/*/matching/score.json"):
        try:
            pairs = json.loads(score.read_text(encoding="utf-8"))["model_store"]["pairs"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for pair, info in pairs.items():
            key = info.get("key") if isinstance(info, dict) else None
            if not (isinstance(key, str) and SAFE_NAME.match(key) and SAFE_NAME.match(pair)):
                continue
            if source not in pair.split("__"):
                continue  # a benchmark pair's model is shared by every job
            shutil.rmtree(model_store / pair / key, ignore_errors=True)
            try:
                (model_store / pair).rmdir()  # only if no other model is left
            except OSError:
                pass
