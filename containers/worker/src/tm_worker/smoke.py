"""`tm-worker smoke`: run the three stage tools on small fixtures, as one job would, and check fused.csv."""

from __future__ import annotations

import csv
import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from .settings import Settings

log = logging.getLogger("tm_worker.smoke")

MAPPING_FIELDS = ["source_dataset", "source_column", "target_dataset", "target_column", "score", "notes"]
# The stage tools never get the worker's credentials, only what they need to start.
STAGE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "TZ")
REQUIRED_OUTPUTS = ("fused.csv", "candidates.csv", "run.json")


class SmokeError(Exception):
    """A stage failed or an expected file is missing."""


def run_stage(name: str, cmd: Sequence[str | Path], timeout_s: int) -> None:
    env = {k: os.environ[k] for k in STAGE_ENV_KEYS if k in os.environ}
    log.info("%s: %s", name, " ".join(str(c) for c in cmd))
    try:
        done = subprocess.run([str(c) for c in cmd], env=env, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        raise SmokeError(f"{name} did not finish within {timeout_s} s") from None
    except OSError as exc:
        raise SmokeError(f"{name} could not start: {exc}") from None
    if done.returncode != 0:
        raise SmokeError(f"{name} exited with code {done.returncode}")


def prefix_ids(upload: Path, id_column: str, source: str, out: Path) -> int:
    """Copy the upload with each ID prefixed `<source>:` (if it is not already). Returns the row count."""
    prefix = f"{source}:"
    with upload.open(newline="", encoding="utf-8") as src:
        reader = csv.DictReader(src)
        fields = reader.fieldnames or []
        rows = list(reader)
    if id_column not in fields:
        raise SmokeError(f"the upload has no column {id_column!r}")
    for row in rows:
        value = row[id_column]
        row[id_column] = value if value.startswith(prefix) else prefix + value
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as dst:
        writer = csv.DictWriter(dst, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def write_mapping(baseline: Path, source: str, mappings: list[dict[str, str]], out: Path) -> None:
    """The benchmark sources' mapping plus the confirmed mapping of the upload."""
    with baseline.open(newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["source_dataset"] != source]
    for m in mappings:
        rows.append(
            {
                "source_dataset": source,
                "source_column": m["source_column"],
                "target_dataset": "target_schema",
                "target_column": m["target_column"],
                "score": "1.0",
                "notes": "confirmed",
            }
        )
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MAPPING_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_inputs(fixtures: Path, job: Path) -> tuple[str, int]:
    """Lay out <job>/input like `prepare` does. Returns the upload's source name and row count."""
    spec = json.loads((fixtures / "upload_small_spec.json").read_text(encoding="utf-8"))
    source = spec["source_name"]
    data = job / "input" / "data"
    shutil.copytree(fixtures / "baseline_small" / "data", data)
    id_column = next(m["source_column"] for m in spec["mappings"] if m["target_column"] == "id")
    rows = prefix_ids(fixtures / "upload_small.csv", id_column, source, data / f"{source}.csv")
    write_mapping(
        fixtures / "baseline_small" / "schema_mapping.csv",
        source,
        spec["mappings"],
        job / "input" / "schema_mapping.csv",
    )
    return source, rows


def smoke(settings: Settings, fixtures: Path, work: Path) -> Path:
    """Ingestion, then matching on one chunk, then fusion. Returns the fused run folder."""
    job = work / "job"
    if job.exists():
        raise SmokeError(f"{job} already exists: use an empty --work-dir")
    source, rows = write_inputs(fixtures, job)
    log.info("upload source %s: %d rows", source, rows)
    timeout = settings.timeout_chunk_s
    normalized = job / "normalized"
    run_stage(
        "ingestion",
        [
            *settings.ingestion_cmd,
            *("--input-dir", settings.bench_input),
            *("--data-dir", job / "input" / "data"),
            *("--mapping", job / "input" / "schema_mapping.csv"),
            *("--output-dir", normalized),
        ],
        timeout,
    )

    chunk = job / "chunks" / "000"
    (chunk / "normalized").mkdir(parents=True)
    for csv_file in normalized.glob("*.csv"):
        if csv_file.name != "schema_mapping.csv":
            shutil.copy2(csv_file, chunk / "normalized" / csv_file.name)
    (job / "labels-empty").mkdir()
    run_stage(
        "matching",
        [
            *settings.matching_cmd,
            "all",
            *("--normalized-dir", chunk / "normalized"),
            *("--schema", settings.schema_path),
            *("--labels-dir", job / "labels-empty"),
            *("--out-dir", chunk / "matching"),
            *("--model-store", job / "models"),
            *("--workers", "1"),
        ],
        timeout,
    )

    # One chunk: its outputs are the merged result (the real job calls `merge` only for several chunks).
    merged = job / "matching"
    merged.mkdir()
    for name in ("membership.csv", "pairs.csv", "metrics.json"):
        shutil.copy2(chunk / "matching" / name, merged / name)

    run_id = f"smoke-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    run_stage(
        "fusion",
        [
            *settings.fusion_cmd,
            *("--method", "tuned"),
            *("--split", "none"),
            *("--clusters", "pipeline"),
            *("--from-run", settings.frozen_tuned_run),
            *("--bench", settings.bench),
            *("--normalized-dir", normalized),
            *("--membership", merged / "membership.csv"),
            *("--pairs", merged / "pairs.csv"),
            *("--out-root", job / "staging"),
            *("--run-id", run_id),
            *("--added-source", source),
            *("--started-from", "app"),
        ],
        timeout,
    )
    run = job / "staging" / run_id
    missing = [name for name in REQUIRED_OUTPUTS if not (run / name).is_file()]
    if missing:
        raise SmokeError(f"fusion wrote no {', '.join(missing)} in {run}")
    return run


def run_smoke(settings: Settings, fixtures: Path, work_dir: Path | None) -> int:
    keep = work_dir is not None
    work = work_dir if work_dir is not None else Path(tempfile.mkdtemp(prefix="tm-smoke-"))
    work.mkdir(parents=True, exist_ok=True)
    try:
        run = smoke(settings, fixtures, work)
        with (run / "fused.csv").open(newline="", encoding="utf-8") as f:
            fused_rows = sum(1 for _ in csv.reader(f)) - 1  # a quoted value can span lines
        if fused_rows < 1:
            raise SmokeError("fused.csv has no rows")
    except (SmokeError, OSError, KeyError, StopIteration) as exc:
        print(f"smoke: FAILED: {exc}")
        return 1
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    kept = f", kept in {work}" if keep else ""
    print(f"smoke: ok, ingestion, matching and fusion ran; {run.name}/fused.csv has {fused_rows} rows{kept}")
    return 0
