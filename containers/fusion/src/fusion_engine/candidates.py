"""Build the candidate table: one row per (cluster, attribute, source record value).

Inputs (team guide, section 5):
    normalized/<source>.csv   record_id, source, <attributes the source has>      (Andrew)
    normalized/sources.json   per-source dates                                     (Andrew)
    matching/membership.csv   record_id, source, cluster_id                        (Andrew, to confirm)
    matching/pairs.csv        record_id_l, record_id_r, match_probability          (Andrew, to confirm; optional)

Output columns: cluster_id, attribute, record_id, source, value, source_date, match_probability
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd

from .config import ATTRIBUTES, SOURCES
from .rules import is_blank

log = logging.getLogger(__name__)

# API run-folder order first (cluster_id, attribute, record_id, source, value), then fusion extras.
# run_baseline adds `raw_value`, `industry_mapping`, `weak` and `fusion_value` (industry mapping, see industry.py)
# at the end.
CANDIDATE_COLUMNS = [
    "cluster_id",
    "attribute",
    "record_id",
    "source",
    "value",
    "source_date",
    "match_probability",
]


# Files in the normalized folder that aren't sources
NOT_SOURCES = {"schema_mapping.csv"}


def load_normalized(normalized_dir: str | Path) -> pd.DataFrame:
    """All normalized source tables stacked: record_id, source, <attributes>.

    The benchmark sources first, in SOURCES order, then every other CSV in the folder by name: a source added by
    the upload pipeline. With only the benchmark sources the result is as before."""
    folder = Path(normalized_dir)
    for source in SOURCES:
        if not (folder / f"{source}.csv").is_file():
            log.warning("normalized table missing: %s", folder / f"{source}.csv")
    added = sorted(p for p in folder.glob("*.csv") if p.stem not in SOURCES and p.name not in NOT_SOURCES)
    frames = []
    for path in [folder / f"{s}.csv" for s in SOURCES if (folder / f"{s}.csv").is_file()] + added:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        missing = {"record_id", "source"} - set(df.columns)
        if missing:
            raise ValueError(f"{path} lacks the agreed columns {sorted(missing)}")
        unknown = set(df.columns) - {"record_id", "source", *ATTRIBUTES}
        if unknown:
            log.info("%s: ignoring non-agreed columns %s", path.name, sorted(unknown))
        frames.append(df[[c for c in ["record_id", "source", *ATTRIBUTES] if c in df.columns]])
    if not frames:
        raise FileNotFoundError(f"no normalized tables in {normalized_dir}")
    return pd.concat(frames, ignore_index=True)


def load_source_dates(sources_json: str | Path | None) -> dict[str, str | None]:
    """source -> coverage_end (the 'as of' date of the source's values)."""
    if not sources_json or not Path(sources_json).is_file():
        log.warning("sources.json not found (%s); source_date will be empty", sources_json)
        return {}
    meta = json.loads(Path(sources_json).read_text(encoding="utf-8"))
    return {s: (m or {}).get("coverage_end") for s, m in meta.items()}


def record_match_probability(membership: pd.DataFrame, pairs: pd.DataFrame | None) -> pd.Series:
    """record_id -> highest match probability to another record of its own cluster (NaN if unknown)."""
    if pairs is None or pairs.empty:
        return pd.Series(dtype=float)
    cl = membership.set_index("record_id")["cluster_id"]
    p = pairs.assign(cl=pairs["record_id_l"].map(cl), cr=pairs["record_id_r"].map(cl))
    p = p[p["cl"].notna() & (p["cl"] == p["cr"])]
    both = pd.concat(
        [
            p[["record_id_l", "match_probability"]].rename(columns={"record_id_l": "record_id"}),
            p[["record_id_r", "match_probability"]].rename(columns={"record_id_r": "record_id"}),
        ]
    )
    return both.groupby("record_id")["match_probability"].max()


def build_candidates(
    membership: pd.DataFrame,
    normalized: pd.DataFrame,
    source_dates: dict[str, str | None] | None = None,
    pairs: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Long candidate table for every cluster in `membership` and every non-blank attribute value."""
    membership = membership.astype({"record_id": str, "cluster_id": str})
    recs = normalized.merge(membership[["record_id", "cluster_id"]], on="record_id", how="inner")
    n_unmatched = len(set(membership["record_id"]) - set(normalized["record_id"]))
    if n_unmatched:
        log.warning("%d membership records have no normalized row", n_unmatched)
    attrs = [a for a in ATTRIBUTES if a in recs.columns]
    long = recs.melt(
        id_vars=["cluster_id", "record_id", "source"],
        value_vars=attrs,
        var_name="attribute",
        value_name="value",
    )
    long = long[~long["value"].map(is_blank)].copy()
    long["source_date"] = long["source"].map(source_dates or {})
    long["match_probability"] = long["record_id"].map(record_match_probability(membership, pairs))
    long["attribute"] = pd.Categorical(long["attribute"], categories=ATTRIBUTES, ordered=True)
    long = long.sort_values(["cluster_id", "attribute", "source", "record_id"], kind="stable")
    long["attribute"] = long["attribute"].astype(str)
    return long[CANDIDATE_COLUMNS].reset_index(drop=True)
