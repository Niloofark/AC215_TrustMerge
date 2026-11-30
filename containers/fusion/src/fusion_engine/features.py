"""Features for the calibrated confidence model (MS3): one row per candidate value.

Each candidate value of a fusion run (candidates.csv) gets the clues the model uses to predict whether it is
correct, and, for graded gold cells, its label. Sources are counted, not records, as in the MS2 agreement
confidence: two records of one source saying the same thing are one vote.

    fusion-features --run /data/runs/<run_id>      # writes /data/runs/<run_id>/features.csv

Inputs (all in the run folder, plus the benchmark files for labels and value checks):
    candidates.csv    one row per candidate value (fusion_value is the value fusion used)
    membership.csv    clusters of the run (gold or pipeline), for cluster size and gold anchors
    run.json          the run's split, which picks the gold used for labels
    <bench>/use cases/companies/base/input/schemamatching/   target_schema.json and the CLDR / GICS taxonomies

Source reliability is NOT computed here: it must be estimated out-of-fold during training, so that no company
helps grade itself.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
from pathlib import Path

import pandas as pd

from ._madi.fusion_gold import anchors_by_cluster
from .benchmark_adapter import gold_cells, task_dir
from .config import DEFAULT_BENCH, DOMAIN
from .rules import is_blank, to_date, to_list, to_number
from .scoring import MadiScorer, Scorer, values_agree

log = logging.getLogger(__name__)

# Identifiers and label first, then the clues in the order of docs/plan.md section 7.
ID_COLUMNS = ["cluster_id", "attribute", "record_id", "source", "value", "graded", "label"]
FEATURE_COLUMNS = [
    "n_sources",  # different sources giving a value for this cluster and attribute
    "n_records",  # records giving a value (more than n_sources when a source has duplicates)
    "dup_source",  # 1 if some source gave more than one record
    "n_distinct_values",  # how many different values the sources give (same-fact rules)
    "n_agree_sources",  # sources stating the same fact as this value (ambiguous industry labels never count)
    "agree_share",  # n_agree_sources / n_sources
    "unanimous",  # 1 if at least two sources and all of them agree with this value
    "single_source",  # 1 if only one source gives a value
    "recency_gap_days",  # days between this source's data and the newest in the cell (analysis only, see model.py)
    "valid",  # 1 if the value fits the target schema (taxonomy, date range, number range, list size)
    "garbled",  # 1 if the text has broken characters ("Ã©", "â€", the replacement character)
    "money_log_dev",  # assets/revenue: distance, in powers of ten, from the cell's median value
    "money_ratio_bad",  # assets/revenue: revenue/assets of the same record is implausible (scale error)
    "industry_weak",  # 1 if the industry label was mapped to GICS ambiguously
    "has_match_prob",  # 1 if matching gave a probability (pipeline clusters only)
    "match_prob",  # this record's match probability to its cluster (1.0 when unknown)
    "match_prob_min",  # lowest match probability among the cluster's records (1.0 when unknown)
    "match_prob_mean",  # mean match probability among the cluster's records (1.0 when unknown)
    "cluster_size",  # records in the cluster
    "cluster_n_sources",  # different sources in the cluster
]
# Categorical clue: which sources give a value for this cluster and attribute, e.g. "dbpedia+forbes".
# A value is more often right when more (and better) sources cover the company.
CATEGORICAL_FEATURES = ["source_set"]
CATEGORICAL_COLUMNS = ["source", "attribute", *CATEGORICAL_FEATURES]  # one-hot encoded by the model, not here

_GARBLED = re.compile("Ã.|Â.|â€|�")
_MONEY = ("assets", "revenue")
# revenue / assets outside this range means one of the two is off by orders of magnitude
_RATIO_RANGE = (1e-3, 1e2)


# ---------------------------------------------------------------- value checks from the target schema


class SchemaChecks:
    """Is a value valid for its attribute? Rules come from MaDI-Bench's target_schema.json and taxonomies."""

    def __init__(self, schema: dict, countries: set[str] | None = None, industries: set[str] | None = None):
        self.props = schema.get("properties", {})
        self.countries = {c.casefold() for c in (countries or set())}
        self.industries = industries or set()

    @classmethod
    def from_bench(cls, bench: str | Path) -> SchemaChecks:
        return cls.from_folder(task_dir(bench) / "input" / "schemamatching")

    @classmethod
    def from_folder(cls, folder: str | Path) -> SchemaChecks:
        """target_schema.json, CLDR_Country_Taxonomy.csv and GICS_Industry_Taxonomy.csv in one folder."""
        folder = Path(folder)
        schema = json.loads((folder / "target_schema.json").read_text(encoding="utf-8"))
        country_cols = ["Country Name", "Country Short Name", "Country Variant Name"]
        countries = {
            row[c].strip()
            for row in _read_csv(folder / "CLDR_Country_Taxonomy.csv")
            for c in country_cols
            if (row.get(c) or "").strip()
        }
        industries = {row["Industry Name"] for row in _read_csv(folder / "GICS_Industry_Taxonomy.csv")}
        return cls(schema, countries, industries)

    def is_valid(self, attribute: str, value) -> bool:
        if is_blank(value):
            return False
        text = str(value).strip()
        rule = self.props.get(attribute, {})
        if attribute == "country":
            return text.casefold() in self.countries if self.countries else True
        if attribute == "industry":
            return text in self.industries if self.industries else True
        if attribute == "founded":
            ts = to_date(text)
            limits = rule.get("x-pydi-consistency", {})
            lo, hi = (
                to_date(limits.get("minimumDate", "1700-01-01")),
                to_date(limits.get("maximumDate", "2016-12-31")),
            )
            return ts is not None and lo <= ts <= hi
        if attribute in _MONEY:
            number = to_number(text)
            return (
                number is not None
                and number >= rule.get("minimum", 0)
                and ("maximum" not in rule or number <= rule["maximum"])
            )
        if attribute == "keypeople":
            people = to_list(text)
            return rule.get("minItems", 1) <= len(people) <= rule.get("maxItems", 20)
        # name, city: length limits from the schema, and at least one letter
        return rule.get("minLength", 1) <= len(text) <= rule.get("maxLength", 10_000) and any(
            ch.isalpha() for ch in text
        )


def _read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- features


def build_features(
    cands: pd.DataFrame, checks: SchemaChecks | None = None, membership: pd.DataFrame | None = None
) -> pd.DataFrame:
    """One row per candidate value with the clues in FEATURE_COLUMNS (labels are added by add_labels).

    `cands` is a run's candidates.csv: cluster_id, attribute, record_id, source, value, source_date,
    match_probability, and optionally fusion_value and weak (industry mapping)."""
    c = cands.copy()
    c["cluster_id"] = c["cluster_id"].astype(str)
    c["record_id"] = c["record_id"].astype(str)
    if (
        "fusion_value" in c.columns
    ):  # the value fusion compared and chose (GICS industry), see industry.for_app
        c["value"] = c["fusion_value"].where(~c["fusion_value"].map(is_blank), c["value"])
    c["weak"] = c["weak"].map(_as_bool) if "weak" in c.columns else False
    c["source_date"] = pd.to_datetime(c.get("source_date"), errors="coerce")
    c["match_probability"] = pd.to_numeric(c.get("match_probability"), errors="coerce")

    index, rows = [], []
    for (_, attribute), cell in c.groupby(["cluster_id", "attribute"], sort=False):
        for i, row in _cell_features(attribute, cell):
            index.append(i)
            rows.append(row)
    feats = pd.DataFrame(rows, index=index)
    out = c[["cluster_id", "attribute", "record_id", "source", "value"]].join(feats)

    out["money_ratio_bad"] = _money_ratio_bad(c).reindex(out.index).fillna(0).astype(int)
    out["valid"] = [
        int(checks.is_valid(a, v)) if checks else 1
        for a, v in zip(out["attribute"], out["value"], strict=False)
    ]
    out["garbled"] = out["value"].map(lambda v: int(bool(_GARBLED.search(str(v)))))
    out["industry_weak"] = c["weak"].astype(int)

    out = out.join(_cluster_features(c, membership), on="cluster_id")
    out["has_match_prob"] = c["match_probability"].notna().astype(int)
    out["match_prob"] = c["match_probability"].fillna(1.0)
    out["source_set"] = c.groupby(["cluster_id", "attribute"])["source"].transform(
        lambda s: "+".join(sorted(set(s)))
    )
    out["graded"] = 0
    out["label"] = pd.NA
    return out[ID_COLUMNS + FEATURE_COLUMNS + CATEGORICAL_FEATURES].reset_index(drop=True)


def _cell_features(attribute: str, cell: pd.DataFrame) -> list[tuple[int, dict]]:
    """(row index, clues) for each candidate of one cluster and attribute, compared with the others."""
    sources = cell["source"].tolist()
    values = cell["value"].tolist()
    weak = cell["weak"].tolist()
    n_sources = len(set(sources))
    newest = cell["source_date"].max()
    money_logs = [_log10(v) for v in values] if attribute in _MONEY else []
    known_logs = [x for x in money_logs if x is not None]
    median_log = float(pd.Series(known_logs).median()) if known_logs else None

    # group the cell's values into facts (same-fact rules of the app and fusion) to count distinct values
    facts: list[str] = []
    for v in values:
        if not any(values_agree(attribute, v, f) for f in facts):
            facts.append(v)

    rows = []
    for i, (index, row) in enumerate(cell.iterrows()):
        agree = {
            s
            for s, v, w in zip(sources, values, weak, strict=False)
            if not w and values_agree(attribute, v, row["value"])
        }
        gap = (newest - row["source_date"]).days if pd.notna(newest) and pd.notna(row["source_date"]) else 0
        dev = (
            abs(money_logs[i] - median_log)
            if money_logs and money_logs[i] is not None and median_log is not None
            else 0.0
        )
        rows.append(
            (
                index,
                {
                    "n_sources": n_sources,
                    "n_records": len(cell),
                    "dup_source": int(len(cell) > n_sources),
                    "n_distinct_values": len(facts),
                    "n_agree_sources": len(agree),
                    "agree_share": len(agree) / n_sources if n_sources else 0.0,
                    "unanimous": int(n_sources >= 2 and len(agree) == n_sources),
                    "single_source": int(n_sources == 1),
                    "recency_gap_days": int(gap),
                    "money_log_dev": round(dev, 4),
                },
            )
        )
    return rows


def _cluster_features(c: pd.DataFrame, membership: pd.DataFrame | None) -> pd.DataFrame:
    """Per cluster: size, sources, and the match probabilities of its records."""
    if membership is not None and not membership.empty:
        m = membership.astype({"record_id": str, "cluster_id": str})
        size = m.groupby("cluster_id").agg(
            cluster_size=("record_id", "nunique"), cluster_n_sources=("source", "nunique")
        )
    else:
        size = c.groupby("cluster_id").agg(
            cluster_size=("record_id", "nunique"), cluster_n_sources=("source", "nunique")
        )
    probs = c.drop_duplicates("record_id").groupby("cluster_id")["match_probability"]
    size["match_prob_min"] = probs.min().reindex(size.index).fillna(1.0)
    size["match_prob_mean"] = probs.mean().reindex(size.index).fillna(1.0)
    return size


def _money_ratio_bad(c: pd.DataFrame) -> pd.Series:
    """1 for an assets or revenue value whose record's revenue/assets ratio is implausible."""
    money = c[c["attribute"].isin(_MONEY)]
    wide = money.pivot_table(index="record_id", columns="attribute", values="value", aggfunc="first")
    if not set(_MONEY) <= set(wide.columns):
        return pd.Series(0, index=money.index)
    ratio = wide["revenue"].map(to_number) / wide["assets"].map(to_number).where(lambda s: s > 0)
    bad = ~ratio.between(*_RATIO_RANGE) & ratio.notna()
    return money["record_id"].map(bad).fillna(False).astype(int)


def _log10(v) -> float | None:
    number = to_number(v)
    return math.log10(number) if number is not None and number > 0 else None


def _as_bool(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


# ---------------------------------------------------------------- labels


def add_labels(
    feats: pd.DataFrame, gold: pd.DataFrame, membership: pd.DataFrame, scorer: Scorer | None = None
) -> pd.DataFrame:
    """label = 1 if the candidate value is correct for a graded gold cell (MaDI-Bench comparator), else 0.

    Candidates of cells that are not graded keep an empty label (graded = 0): they are scored by the model
    but not used to train or evaluate it."""
    scorer = scorer or MadiScorer()
    anchors = anchors_by_cluster(membership.astype({"record_id": str, "cluster_id": str}), DOMAIN)
    cluster_of = {str(a): str(cid) for cid, a in anchors.items()}
    gold_value = {
        (cluster_of[str(g.anchor_id)], g.attribute): g.gold_value
        for g in gold.itertuples(index=False)
        if str(g.anchor_id) in cluster_of
    }
    out = feats.copy()
    keys = list(zip(out["cluster_id"].astype(str), out["attribute"], strict=False))
    out["graded"] = [int(k in gold_value) for k in keys]
    out["label"] = pd.array(
        [
            int(scorer.is_correct(k[1], v, gold_value[k])) if k in gold_value else pd.NA
            for k, v in zip(keys, out["value"], strict=False)
        ],
        dtype="Int64",
    )
    return out


# ---------------------------------------------------------------- run folders


def features_for_run(run_dir: str | Path, bench: str | Path = DEFAULT_BENCH) -> Path:
    """Write <run_dir>/features.csv and return its path."""
    run_dir = Path(run_dir)
    cands = pd.read_csv(run_dir / "candidates.csv", dtype=str, keep_default_na=False)
    membership = (
        pd.read_csv(run_dir / "membership.csv", dtype=str) if (run_dir / "membership.csv").is_file() else None
    )
    split = (
        json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("split", "none")
        if (run_dir / "run.json").is_file()
        else "none"
    )

    feats = build_features(cands, SchemaChecks.from_bench(bench), membership)
    if split in ("validation", "test") and membership is not None:
        feats = add_labels(feats, gold_cells(bench, split), membership)
    out = run_dir / "features.csv"
    feats.to_csv(out, index=False)
    graded = feats[feats["graded"] == 1]
    log.info(
        "features: %d candidates, %d in graded cells (%d correct) | split=%s | %s",
        len(feats),
        len(graded),
        int(graded["label"].sum()) if len(graded) else 0,
        split,
        out,
    )
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="fusion run folder (with candidates.csv)")
    ap.add_argument("--bench", default=DEFAULT_BENCH, help="MaDI-Bench folder (pinned commit)")
    return ap.parse_args(argv)


def cli(argv: list[str] | None = None) -> None:
    """Console entry point (`fusion-features`)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args = parse_args(argv)
    features_for_run(args.run, args.bench)
