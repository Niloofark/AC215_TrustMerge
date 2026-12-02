"""The stage commands (argument arrays), their environments, and a runner that never leaves a child behind."""

from __future__ import annotations

import logging
import math
import os
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .settings import Settings

log = logging.getLogger("tm_worker.stages")

TIMEOUT_MARGIN_S = 60  # a stage stops this long before RQ's own timeout
KILL_GRACE_S = 10  # SIGTERM first, SIGKILL after this
LOG_CAP_BYTES = 5 * 1024 * 1024
LOG_TAIL_BYTES = 64 * 1024  # past the cap, the log keeps its first part and this much of the end
JEV_CUTOFF = "0.5"  # provisional (MS5 picks it on validation)
JEV_MATCHING_SHARE = 0.4  # of the run's budget; fusion gets the rest
JEV_MAX_CANDIDATES = "5"

# The stage tools get only these, never the worker's credentials.
STAGE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "TZ")
JEV_ENV_KEYS = ("OPENROUTER_API_KEY", "TM_JEV_BASE_URL", "TM_JEV_MODEL", "TM_JEV_RESPONSE_MODEL")


class StepFailed(Exception):
    """A step ends the job: `code` is the job's error_code and `stage` the job stage that failed."""

    def __init__(self, code: str, stage: str, detail: str = ""):
        super().__init__(f"{code} in {stage}: {detail}" if detail else f"{code} in {stage}")
        self.code, self.stage = code, stage


@dataclass(frozen=True)
class Stage:
    name: str  # for the log
    failure_code: str  # an unexpected nonzero exit means this error code
    job_stage: str  # the job stage it runs in
    jev: bool = False  # exits 3, 4 and 5 mean the Jev errors, and the Jev settings reach its environment


INGEST = Stage("ingestion", "ingestion_failed", "preparing")
MATCH = Stage("matching", "matching_failed", "matching")
JEV_MATCH = Stage("jev-match", "matching_failed", "matching", jev=True)
MERGE = Stage("merge", "merge_failed", "merging")
FUSE = Stage("fusion", "fusion_failed", "fusing")
FUSE_JEV = Stage("fusion-jev", "fusion_failed", "fusing", jev=True)
JEV_EXIT_CODES = {3: "jev_budget_exceeded", 4: "jev_unavailable", 5: "jev_error"}


def stage_env(env: Mapping[str, str], jev: bool = False) -> dict[str, str]:
    keys = STAGE_ENV_KEYS + (JEV_ENV_KEYS if jev else ())
    return {k: env[k] for k in keys if k in env}


def failure_code(stage: Stage, returncode: int) -> str:
    if stage.jev and returncode in JEV_EXIT_CODES:
        return JEV_EXIT_CODES[returncode]
    return stage.failure_code


# ---- the runner -------------------------------------------------------------------------------------------


def _pump(stream, path: Path, cap: int) -> None:
    """Copy a stage's output to its log: the first part up to the cap, then only the end of it."""
    head_cap = max(cap - LOG_TAIL_BYTES, 0)
    head = 0
    tail = bytearray()
    with path.open("ab") as out:
        for block in iter(lambda: stream.read(65536), b""):
            if head < head_cap:
                take = block[: head_cap - head]
                out.write(take)
                head += len(take)
                block = block[len(take) :]
            if block:
                tail += block
                del tail[: max(len(tail) - min(LOG_TAIL_BYTES, cap), 0)]
        if tail:
            out.write(b"\n[... output cut: the log is capped ...]\n" + bytes(tail))


def kill_group(proc: subprocess.Popen, grace_s: float | None = None) -> None:
    """SIGTERM to the stage's process group, then SIGKILL after the grace time. No child outlives its step."""
    grace = KILL_GRACE_S if grace_s is None else grace_s
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # whatever ignored SIGTERM, or outlived the leader
    except ProcessLookupError:
        pass
    proc.wait()


def run_stage(
    stage: Stage,
    cmd: Sequence[str | Path],
    env: Mapping[str, str],
    timeout_s: float,
    log_path: Path,
) -> None:
    """Run one stage in its own process group; raise StepFailed on a nonzero exit or a timeout."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    used = log_path.stat().st_size if log_path.exists() else 0
    with log_path.open("ab") as f:
        f.write(f"== {stage.name}\n".encode())
    args = [str(c) for c in cmd]
    log.info("%s: %s", stage.name, " ".join(args))
    try:
        proc = subprocess.Popen(
            args,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        raise StepFailed(
            stage.failure_code, stage.job_stage, f"could not start {stage.name}: {exc}"
        ) from None
    pump = threading.Thread(
        target=_pump, args=(proc.stdout, log_path, max(LOG_CAP_BYTES - used, 0)), daemon=True
    )
    pump.start()
    timed_out = False
    try:
        try:
            proc.wait(timeout=max(timeout_s, 0.1))
        except subprocess.TimeoutExpired:
            timed_out = True
    finally:
        # Also on RQ's own timeout, a stop request or any other exception: the group never outlives the step.
        if timed_out or proc.poll() is None:
            kill_group(proc)
        else:
            _sweep(proc)
        pump.join(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()
    if timed_out:
        raise StepFailed("stage_timeout", stage.job_stage, f"{stage.name} exceeded {timeout_s:.0f} s")
    if proc.returncode != 0:
        raise StepFailed(
            failure_code(stage, proc.returncode),
            stage.job_stage,
            f"{stage.name} exited with {proc.returncode}",
        )


def _sweep(proc: subprocess.Popen) -> None:
    """The stage's leader has exited: kill anything it left in the group."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class Deadline:
    """A step's time budget: RQ's timeout for the step, less the margin."""

    def __init__(self, rq_timeout_s: float):
        self.end = time.monotonic() + max(rq_timeout_s - TIMEOUT_MARGIN_S, 1)

    def left(self) -> float:
        return max(self.end - time.monotonic(), 0.1)


# ---- command arrays ---------------------------------------------------------------------------------------


def ingest_cmd(settings: Settings, job: Path) -> list[str | Path]:
    return [
        *settings.ingestion_cmd,
        *("--input-dir", settings.bench_input),
        *("--data-dir", job / "input" / "data"),
        *("--mapping", job / "input" / "schema_mapping.csv"),
        *("--output-dir", job / "normalized"),
    ]


def match_cmd(settings: Settings, job: Path, k: int) -> list[str | Path]:
    chunk = job / "chunks" / f"{k:03d}"
    return [
        *settings.matching_cmd,
        "all",
        *("--normalized-dir", chunk / "normalized"),
        *("--schema", settings.schema_path),
        *("--labels-dir", job / "labels-empty"),  # no gold labels in a user job
        *("--out-dir", chunk / "matching"),
        *("--model-store", settings.model_store),
        *("--workers", "1"),
    ]


def money(usd: float) -> str:
    """Dollars for a command line, rounded down to a millionth so the parts never add up past the whole."""
    return f"{math.floor(usd * 1_000_000) / 1_000_000:.6f}"


def jev_match_cmd(settings: Settings, job: Path, k: int, source: str, chunks_total: int) -> list[str | Path]:
    per_chunk = settings.jev_max_usd_per_run * JEV_MATCHING_SHARE / chunks_total
    return [
        *settings.jev_match_cmd,
        *("--chunk-dir", job / "chunks" / f"{k:03d}"),
        *("--added-source", source),
        *("--max-usd", money(per_chunk)),
        *("--cache", job / "jev" / f"matching-cache-{k:03d}.jsonl"),
        *("--max-candidates", JEV_MAX_CANDIDATES),
    ]


def merge_cmd(settings: Settings, job: Path, chunks_total: int, source: str, jev: bool) -> list[str | Path]:
    cmd: list[str | Path] = [
        *settings.matching_cmd,
        "merge",
        "--chunk-dirs",
        *(job / "chunks" / f"{k:03d}" for k in range(chunks_total)),
        *("--normalized-dir", job / "normalized"),
        *("--schema", settings.schema_path),
        *("--labels-dir", job / "labels-empty"),
        *("--out-dir", job / "matching"),
        *("--added-source", source),
    ]
    if jev:
        cmd += ["--jev-cutoff", JEV_CUTOFF]
    return cmd


def fuse_cmd(
    settings: Settings, job: Path, run_id: str, source: str, method: str, *, jev_upload_only: bool = False
) -> list[str | Path]:
    cmd: list[str | Path] = [*settings.fusion_cmd, "--method", method]
    # The calibrated model brings its own rules; the others take the frozen tuned ones.
    if method == "calibrated":
        cmd += ["--model", settings.calibrated_model_dir]
    else:
        cmd += ["--from-run", settings.frozen_tuned_run]
    cmd += [
        *("--split", "none"),  # no gold in a user job
        *("--clusters", "pipeline"),
        *("--bench", settings.bench),
        *("--normalized-dir", job / "normalized"),
        *("--membership", job / "matching" / "membership.csv"),
        *("--pairs", job / "matching" / "pairs.csv"),
        *("--out-root", job / "staging"),
        *("--run-id", run_id),
        *("--added-source", source),
        *("--started-from", "app"),
    ]
    if method == "jev":
        if jev_upload_only:
            cmd.append("--jev-upload-only")
        cmd += ["--jev-max-usd", money(settings.jev_max_usd_per_run * (1 - JEV_MATCHING_SHARE))]
        cmd += ["--jev-cache", settings.jev_cache_dir / "fusion-cache.jsonl"]
    return cmd
