"""MaDI-Bench Companies files -> the tables fusion needs for evaluation.

Uses the vendored MaDI-Bench gold loader (fusion_engine._madi) so gold values, anchors and value
preparation are exactly the benchmark's.

    gold_cells(bench, split)        one row per graded gold cell: anchor_id, gold_id, attribute, gold_value
    gold_membership(bench, split)   gold clusters: record_id, source, cluster_id (= gold <id>)
    raw_tables(bench)               the raw source tables renamed to the target schema (for error analysis)
    source_dates_from_metadata(bench)  fallback when normalized/sources.json is absent
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ._madi.fusion_gold import ANCHOR_ID, gold_path, gold_version, is_present, load_gold, parse_gold_xml
from .config import ATTRIBUTES, SOURCES, TASK_SUBDIR, source_of


def task_dir(bench: str | Path) -> Path:
    path = Path(bench) / TASK_SUBDIR
    if not path.is_dir():
        raise FileNotFoundError(f"MaDI-Bench Companies task not found at {path}")
    return path


def gold_cells(bench: str | Path, split: str) -> pd.DataFrame:
    """Graded gold cells (gold v2: blanked cells are not graded), values prepared as the scorer does."""
    gold = load_gold(task_dir(bench), split)
    attrs = [a for a in ATTRIBUTES if a in gold.columns]
    long = gold.melt(
        id_vars=[ANCHOR_ID, "cluster_id"], value_vars=attrs, var_name="attribute", value_name="gold_value"
    )
    long = long[long["gold_value"].map(is_present)]
    long = long.rename(columns={ANCHOR_ID: "anchor_id", "cluster_id": "gold_id"})
    long.attrs["gold_version"] = gold.attrs.get("gold_version")
    return long.reset_index(drop=True)


def _em_positive_pairs(task: Path) -> pd.DataFrame:
    """All labeled matching pairs marked True (forbes->dbpedia and forbes->fullcontact, every split)."""
    frames = []
    for path in sorted((task / "input" / "entitymatching").glob("*.csv")):
        df = pd.read_csv(path, header=None, names=["id1", "id2", "label"], dtype=str)
        frames.append(df[df["label"].str.strip().str.lower() == "true"][["id1", "id2"]])
    return (
        pd.concat(frames, ignore_index=True).drop_duplicates()
        if frames
        else pd.DataFrame(columns=["id1", "id2"])
    )


def gold_membership(bench: str | Path, split: str) -> pd.DataFrame:
    """Gold clusters for the gold entities of a split.

    Members of a gold entity = its <id> + every record named in a provenance attribute (the benchmark's own
    gold membership) + every record labeled as a match of its <id> in the entity-matching label files.
    cluster_id = the gold <id>. Records of other entities are not included (fusion on gold clusters only
    needs the gold entities).
    """
    task = task_dir(bench)
    _, members = parse_gold_xml(gold_path(task, split), "companies")
    pos = _em_positive_pairs(task)
    extra = pd.concat(
        [
            pos.rename(columns={"id1": "cluster_id", "id2": "record_id"}),
            pos.rename(columns={"id2": "cluster_id", "id1": "record_id"}),
        ]
    )
    extra = extra[extra["cluster_id"].isin(set(members["cluster_id"]))]
    m = pd.concat([members, extra[["record_id", "cluster_id"]]], ignore_index=True).drop_duplicates()
    m["source"] = m["record_id"].map(source_of)
    dup = m.duplicated("record_id", keep=False)
    if dup.any():  # a record labeled into two gold entities: keep the first, deterministically
        m = m.sort_values(["record_id", "cluster_id"]).drop_duplicates("record_id")
    return m[["record_id", "source", "cluster_id"]].reset_index(drop=True)


def raw_tables(bench: str | Path) -> pd.DataFrame:
    """Raw source tables with columns renamed by the gold schema mapping: record_id, source, <attributes>.
    Used only to tell normalization errors from unrecoverable ones."""
    task = task_dir(bench)
    mapping = json.loads(
        (task / "input" / "schemamatching" / "sm_mapping_gold.json").read_text(encoding="utf-8")
    )
    frames = []
    for source in SOURCES:
        cols = {
            m["source_column"]: ("record_id" if m["target_column"] == "id" else m["target_column"])
            for m in mapping["mappings"]
            if m["source_dataset"] == source and m.get("label", True)
        }
        df = pd.read_csv(task / "input" / "data" / f"{source}.csv", dtype=str, keep_default_na=False)
        df = df[list(cols)].rename(columns=cols)
        df["source"] = source
        frames.append(df[["record_id", "source", *[a for a in ATTRIBUTES if a in df.columns]]])
    return pd.concat(frames, ignore_index=True)


def source_dates_from_metadata(bench: str | Path) -> dict[str, str | None]:
    """source -> end of temporalCoverage, read from the benchmark metadata files."""
    out = {}
    for source in SOURCES:
        meta = json.loads(
            (task_dir(bench) / "input" / "data" / f"{source}_metadata.json").read_text(encoding="utf-8")
        )
        cov = meta.get("temporalCoverage") or ""
        out[source] = cov.split("/")[-1] if "/" in cov else (cov or None)
    return out


def bench_gold_version(bench: str | Path) -> str:
    return gold_version(task_dir(bench))
