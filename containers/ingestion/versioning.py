"""Data versioning for ingestion, called from cli.py after the normalized CSVs are written (step 8).

Outputs:
    /data/normalized/sources.json    per-source dates for fusion (team guide, section 5.2), from <source>_metadata.json
    /data/normalized/manifest.json   which code and data produced data/normalized: the ingestion version, the
                                     MaDI-Bench and PyDI commits, whether the schema mapping was cached, and the
                                     sha256 of every file ingestion read and wrote

Both files have no timestamps and sorted keys, so rerunning ingestion on the same inputs writes byte-identical
files, and `git diff data/normalized` only shows real changes.
"""

import hashlib
import json
import re
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

PYPROJECT_PATH = Path(__file__).with_name("pyproject.toml")
PYDI_PACKAGE = "uma-pydi"
COMMIT = re.compile(r"\b[0-9a-f]{40}\b")


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Write indented JSON with sorted keys and LF line endings, so the same data always gives the same bytes."""
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def project_versions(pyproject_path: Path = PYPROJECT_PATH) -> tuple[str, str]:
    """The ingestion version and the PyDI commit pinned in pyproject.toml."""
    with open(pyproject_path, "rb") as f:
        project = tomllib.load(f)["project"]
    pins = [dep for dep in project["dependencies"] if re.match(rf"{PYDI_PACKAGE}\s*@", dep)]
    commit = COMMIT.search(pins[0].rsplit("@", 1)[-1]) if len(pins) == 1 else None
    if not commit:
        raise ValueError(f"{pyproject_path}: expected one {PYDI_PACKAGE} dependency pinned to a full commit")
    return project["version"], commit.group()


def madi_commit(input_dir: Path) -> tuple[str, Path]:
    """The MaDI-Bench commit named in the nearest SOURCE.md above the input folder, and that file."""
    for folder in input_dir.parents:
        source_md = folder / "SOURCE.md"
        if source_md.is_file():
            commits = set(COMMIT.findall(source_md.read_text(encoding="utf-8")))
            if len(commits) != 1:
                raise ValueError(f"{source_md}: expected one pinned MaDI-Bench commit, found {len(commits)}")
            return commits.pop(), source_md
    raise FileNotFoundError(f"No SOURCE.md with the MaDI-Bench commit above {input_dir}")


def iso_date(value: object, path: Path, field: str) -> str | None:
    """A YYYY-MM-DD date, or None when the metadata has no value ("" or ".." for an open interval end)."""
    if value is None or value in ("", ".."):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{path}: {field} {value!r} is not a YYYY-MM-DD date") from None


def source_details(metadata_path: Path) -> dict[str, str | None]:
    """One sources.json entry from a schema.org Dataset metadata file.

    date_published is datePublished, and coverage_start / coverage_end split temporalCoverage
    ("2013-01-01/2013-12-31"). trust is a user preference that the metadata doesn't hold, so it is null.
    A missing metadata file or field gives null instead of a guessed date.
    """
    if not metadata_path.is_file():
        print(f"  {metadata_path.name} not found; dates for this source are null")
        return {"date_published": None, "coverage_start": None, "coverage_end": None, "trust": None}

    meta = json.loads(metadata_path.read_text(encoding="utf-8"))
    coverage = meta.get("temporalCoverage")
    parts = [None, None] if coverage is None else str(coverage).split("/")
    if len(parts) > 2:
        raise ValueError(f"{metadata_path}: temporalCoverage {coverage!r} is not a start/end interval")
    return {
        "date_published": iso_date(meta.get("datePublished"), metadata_path, "datePublished"),
        "coverage_start": iso_date(parts[0], metadata_path, "temporalCoverage"),
        "coverage_end": iso_date(parts[-1], metadata_path, "temporalCoverage"),
        "trust": None,
    }


def files_read(
    input_dir: Path,
    sources_dir: Path,
    target_schema: dict[str, Any],
    source_names: list[str],
    mapping_path: Path,
    mapping_cached: bool,
) -> list[Path]:
    """The files cli.py steps 1-6 read: schema, its taxonomies, gold mapping, cached mapping, source CSVs."""
    schemamatching = input_dir / "schemamatching"
    paths = [schemamatching / "target_schema.json"]
    # Country and industry lists; their paths in the schema start at the input folder's parent
    for spec in target_schema.get("properties", {}).values():
        if spec.get("x-pydi-taxonomy"):
            paths.append(input_dir.parent / spec["x-pydi-taxonomy"])
    if (schemamatching / "sm_mapping_gold.json").exists():
        paths.append(schemamatching / "sm_mapping_gold.json")
    if mapping_cached:
        paths.append(mapping_path)
    paths += [sources_dir / f"{name}.csv" for name in source_names]
    return paths


def hashes(paths: list[Path], data_dir: Path) -> dict[str, str]:
    """data/<path relative to the data folder> -> sha256, the same path as from the repo root."""
    return {(Path("data") / path.relative_to(data_dir)).as_posix(): sha256(path) for path in paths}


def recorded_mapping_model(manifest_path: Path, mapping_key: str, mapping_digest: str) -> str | None:
    """The model an earlier manifest names for this exact schema mapping file, or None if no manifest does."""
    try:
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # A hand-edited or half-merged manifest counts as no record, like an unreadable one
    if not isinstance(previous, dict):
        return None
    recorded = [previous.get(key) for key in ("inputs", "outputs")]
    if not any(isinstance(files, dict) and files.get(mapping_key) == mapping_digest for files in recorded):
        return None
    mapping = previous.get("schema_mapping")
    model = mapping.get("model") if isinstance(mapping, dict) else None
    return model if isinstance(model, str) else None


def write_versioning(
    *,
    data_dir: Path,
    input_dir: Path,
    sources_dir: Path,
    output_dir: Path,
    mapping_path: Path,
    mapping_cached: bool,
    gemini_model: str,
    target_schema: dict[str, Any],
    source_names: list[str],
) -> None:
    """Write sources.json, then manifest.json with the hashes of every file read and written."""
    print("Step 8: write sources.json and manifest.json")
    metadata_paths = [sources_dir / f"{name}_metadata.json" for name in source_names]
    sources_path = output_dir / "sources.json"
    write_json(
        sources_path,
        {name: source_details(path) for name, path in zip(source_names, metadata_paths, strict=False)},
    )

    madi, source_md = madi_commit(input_dir)
    code_version, pydi = project_versions()
    inputs = files_read(input_dir, sources_dir, target_schema, source_names, mapping_path, mapping_cached)
    inputs += [path for path in metadata_paths if path.is_file()] + [source_md]
    outputs = [output_dir / f"{name}.csv" for name in source_names]
    outputs += ([] if mapping_cached else [mapping_path]) + [sources_path]

    manifest_path = output_dir / "manifest.json"
    # A cached mapping was made by an earlier run, so keep the model that run recorded for this exact file
    # (null when no manifest vouches for it) instead of the model cli.py would use today.
    ((mapping_key, mapping_digest),) = hashes([mapping_path], data_dir).items()
    model = (
        recorded_mapping_model(manifest_path, mapping_key, mapping_digest) if mapping_cached else gemini_model
    )
    write_json(
        manifest_path,
        {
            "container": "ingestion",
            "code_version": code_version,
            "madi_commit": madi,
            "pydi_commit": pydi,
            "schema_mapping": {"status": "cached" if mapping_cached else "generated", "model": model},
            "inputs": hashes(inputs, data_dir),
            "outputs": hashes(outputs, data_dir),
        },
    )
    print(f"  {len(inputs)} inputs and {len(outputs)} outputs hashed -> {sources_path}, {manifest_path}")
