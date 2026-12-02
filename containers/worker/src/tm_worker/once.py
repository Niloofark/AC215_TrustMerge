"""Compute one accepted job in private scratch space. A successful result appears in one rename."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from . import publish, stages
from .settings import Settings
from .tasks import match_files, merge_files, prepare_files, run_id_of


def run_once(settings: Settings, job_dir: Path) -> Path:
    job_id = job_dir.name
    if not re.fullmatch(r"[0-9a-f]{16}", job_id):
        raise ValueError("expected a directory named for the 16-character job ID")
    spec = json.loads((job_dir / "spec.json").read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or spec.get("job_id") != job_id:
        raise ValueError("spec.json must match the staged job ID")
    source = spec.get("source_name")
    if (
        not isinstance(source, str)
        or len(source) > 40
        or not re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", source)
    ):
        raise ValueError("invalid source name")
    if (spec.get("matching_method"), spec.get("fusion_method")) != ("splink", "tuned"):
        raise ValueError("run-once requires Splink matching and tuned fusion")
    mappings = spec.get("mappings")
    if (
        not isinstance(mappings, list)
        or not 2 <= len(mappings) <= 50
        or not all(
            isinstance(m, dict)
            and all(isinstance(m.get(k), str) and m[k] for k in ("source_column", "target_column"))
            for m in mappings
        )
    ):
        raise ValueError("invalid column mappings")
    created = spec.get("created_at")
    if not isinstance(created, str) or not created.endswith("Z"):
        raise ValueError("expected a UTC creation timestamp")
    run_id = run_id_of(created, job_id)
    results = job_dir / "results"
    publish.check_free(run_id, results)

    with TemporaryDirectory(prefix=".attempt-", dir=job_dir) as scratch:
        job = Path(scratch)
        settings = replace(settings, model_store=job / "models")
        (job / "input").mkdir()
        shutil.copyfile(job_dir / "input" / "upload.csv", job / "input" / "upload.csv")
        sizes = prepare_files(
            settings, job, source, mappings, stages.Deadline(settings.timeout_prepare_s), job / "prepare.log"
        )
        for k in range(len(sizes)):
            match_files(
                settings,
                job,
                k,
                spec,
                len(sizes),
                stages.Deadline(settings.timeout_chunk_s),
                job / f"match-{k}.log",
            )
        deadline = stages.Deadline(settings.timeout_reduce_s)
        logfile = job / "reduce.log"
        merge_files(settings, job, source, len(sizes), False, deadline, logfile)
        stages.run_stage(
            stages.FUSE,
            stages.fuse_cmd(settings, job, run_id, source, "tuned"),
            stages.stage_env(os.environ),
            deadline.left(),
            logfile,
        )
        staged = job / "staging" / run_id
        publish.check_run(staged, run_id, source)
        return publish.rename_into(staged, results, run_id)
