"""What `prepare` lays out in a job folder: the mapping, the prefixed upload, and the chunks."""

from __future__ import annotations

import csv
import io
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path

MAPPING_FIELDS = ["source_dataset", "source_column", "target_dataset", "target_column", "score", "notes"]
NOT_A_SOURCE = "schema_mapping.csv"  # ingestion's copy of the mapping sits beside the normalized sources


class InputError(Exception):
    """The job's input cannot be laid out. `code` is the job's error_code."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def compose_mapping(bench_csv: str, source: str, mappings: Iterable[Mapping[str, str]]) -> str:
    """The benchmark's saved mapping without the rows of `source`, plus the confirmed rows of `source`."""
    bench = list(csv.DictReader(io.StringIO(bench_csv)))
    fields = list(bench[0]) if bench else []
    fields += [f for f in MAPPING_FIELDS if f not in fields]
    rows = [row for row in bench if row["source_dataset"] != source]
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
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields, restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def check_coverage(data_dir: Path, mapping_csv: Path) -> None:
    """Every source in `data_dir` needs mapping rows, one for `id`; otherwise ingestion would ask Gemini."""
    with mapping_csv.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    targets: dict[str, set[str]] = {}
    for row in rows:
        targets.setdefault(row["source_dataset"], set()).add(row["target_column"])
    for path in sorted(data_dir.glob("*.csv")):
        have = targets.get(path.stem, set())
        if not have:
            raise InputError("mapping_incomplete", f"no mapping rows for the source {path.stem}")
        if "id" not in have:
            raise InputError("mapping_incomplete", f"nothing maps to id for the source {path.stem}")


def write_upload(upload: Path, mappings: list[Mapping[str, str]], source: str, out: Path) -> int:
    """Copy the mapped columns, each ID prefixed `<source>:` unless it already is. Returns the row count."""
    id_column = next((m["source_column"] for m in mappings if m["target_column"] == "id"), None)
    if id_column is None:
        raise InputError("mapping_incomplete", "nothing maps to id")
    columns = list(dict.fromkeys(m["source_column"] for m in mappings))
    prefix = f"{source}:"
    out.parent.mkdir(parents=True, exist_ok=True)
    with (
        upload.open(newline="", encoding="utf-8-sig") as src,
        out.open("w", newline="", encoding="utf-8") as dst,
    ):
        reader = csv.DictReader(src)
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise InputError("mapping_incomplete", f"the upload has no column {missing[0]!r}")
        writer = csv.DictWriter(dst, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        rows = 0
        for row in reader:
            value = (row[id_column] or "").strip()
            if not value:
                raise InputError("ingestion_failed", "a row has an empty ID")
            row[id_column] = value if value.startswith(prefix) else prefix + value
            writer.writerow({c: row[c] for c in columns})
            rows += 1
    return rows


def copy_benchmark(baseline_data_dir: Path, dest: Path) -> list[str]:
    """Copy the benchmark's CSVs and *_metadata.json files. Returns the source names."""
    dest.mkdir(parents=True, exist_ok=True)
    names = []
    for path in sorted(baseline_data_dir.iterdir()):
        if path.suffix == ".csv" or path.name.endswith("_metadata.json"):
            shutil.copy2(path, dest / path.name)
            if path.suffix == ".csv":
                names.append(path.stem)
    return names


def split_chunks(normalized: Path, source: str, job: Path, chunk_rows: int) -> list[int]:
    """Make chunks/<kkk>/normalized/: the benchmark's normalized CSVs as they are, plus a slice of the upload.

    Returns the upload rows of each chunk."""
    benchmark = [p for p in sorted(normalized.glob("*.csv")) if p.name not in (NOT_A_SOURCE, f"{source}.csv")]
    with (normalized / f"{source}.csv").open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    sizes = []
    for k, start in enumerate(range(0, len(rows), chunk_rows)):
        folder = job / "chunks" / f"{k:03d}" / "normalized"
        folder.mkdir(parents=True)
        for path in benchmark:
            shutil.copy2(path, folder / path.name)
        part = rows[start : start + chunk_rows]
        with (folder / f"{source}.csv").open("w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(part)
        sizes.append(len(part))
    return sizes
