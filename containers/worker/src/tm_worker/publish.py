"""Publish a finished run: check it, then move it into the app's folder in one rename."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from pathlib import Path

from .stages import StepFailed

log = logging.getLogger("tm_worker.publish")

REQUIRED_FILES = ("fused.csv", "candidates.csv", "run.json")
PUBLISH_STAGE = "publishing"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def check_run(staging_run: Path, run_id: str, source: str) -> None:
    """Check required files and verify that run.json belongs to this upload."""
    missing = [name for name in REQUIRED_FILES if not (staging_run / name).is_file()]
    if missing:
        raise StepFailed("publish_failed", PUBLISH_STAGE, f"fusion wrote no {', '.join(missing)}")
    try:
        meta = json.loads((staging_run / "run.json").read_text(encoding="utf-8"))
        added, named = meta.get("added_source"), meta.get("run_id", run_id)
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
