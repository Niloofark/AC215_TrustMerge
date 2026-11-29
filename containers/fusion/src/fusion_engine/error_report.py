"""Error analysis of fused outputs: why is each wrong validation value wrong?

Runs on the stored outputs of the published MaDI-Bench pipelines (P1, P3, P4) and on our own fusion runs, so
all are explained with the same categories (validation split only):

    correct
    wrong_candidate   the correct value was in the pipeline's cluster (after its cleaning), another was chosen
    empty_output      the correct value was in the cluster, but nothing was output
    cluster_error     the entity was not produced, or the correct value is only in records the cluster missed
    normalization     no cleaned value is correct, but a raw source value of the entity is (wrong format / lost)
    unrecoverable     no source record of the entity has the value, raw or cleaned
    fusion_or_cleaning  P3 only (its cleaned tables are not published): the correct value is in its cluster's raw
                      values, but we cannot tell whether its cleaning or its fusion lost it

Cleaned values per pipeline: P1 its published normalized tables; P4 rebuilt by running its published
cleaning script (s2_normalize.py) unchanged; ours the candidates.csv of the run; P3 none (estimate).

Usage:
    fusion-errors --madi-full ../../data/raw/MaDI-Bench --bench ../../data/raw/madi \
        --ours "Ours, gold clusters=../../data/runs/<run_id>" --out ../../data/analysis/errors_validation
"""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pandas as pd

from ._madi.fusion_gold import parse_id_list
from ._madi.fusion_score import load_table
from .benchmark_adapter import gold_cells, gold_membership, raw_tables
from .config import ATTRIBUTES, TASK_SUBDIR
from .scoring import MadiScorer, lenient_match

log = logging.getLogger("fusion.errors")

CATEGORIES = [
    "correct",
    "wrong_candidate",
    "empty_output",
    "cluster_error",
    "normalization",
    "unrecoverable",
    "fusion_or_cleaning",
]
P1_FUSED = Path(TASK_SUBDIR) / "output" / "data_fusion" / "fused.csv"
P1_CLEAN = Path(TASK_SUBDIR) / "output" / "normalization"
P3_FUSED = Path("results") / "llm pipeline" / "companies" / "baseline" / "fusion" / "fused_clean.csv"
P4_DIR = Path("results") / "claude code" / "companies" / "baseline"


# ---------------------------------------------------------------- loading pipelines


def _long(df: pd.DataFrame, id_col: str) -> pd.DataFrame:
    """Wide record table -> (record_id, attribute, value) with blanks removed."""
    attrs = [a for a in ATTRIBUTES if a in df.columns]
    out = df.rename(columns={id_col: "record_id"}).melt(
        id_vars=["record_id"], value_vars=attrs, var_name="attribute", value_name="value"
    )
    out = out[out["value"].notna() & (out["value"].astype(str).str.strip() != "")]
    return out.astype({"record_id": str, "value": str})


def _rows_from_fusion_sources(fused: pd.DataFrame) -> dict[str, list[str]]:
    return {str(i): parse_id_list(s) for i, s in zip(fused["_id"], fused["_fusion_sources"], strict=False)}


def _rows_from_membership(membership: pd.DataFrame) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = defaultdict(list)
    for r, c in zip(membership["record_id"].astype(str), membership["cluster_id"].astype(str), strict=False):
        rows[c].append(r)
    return dict(rows)


def load_p1(madi: Path) -> dict:
    fused = load_table(madi / P1_FUSED)
    clean = pd.concat(
        [_long(pd.read_csv(p, dtype=str), "id") for p in sorted((madi / P1_CLEAN).glob("*.csv"))]
    )
    return {"name": "P1 (human)", "fused": fused, "rows": _rows_from_fusion_sources(fused), "clean": clean}


def load_p3(madi: Path) -> dict:
    fused = load_table(madi / P3_FUSED)
    if "keypeople" not in fused.columns and "keypeople_name" in fused.columns:
        fused = fused.rename(columns={"keypeople_name": "keypeople"})
    return {"name": "P3 (LLM)", "fused": fused, "rows": _rows_from_fusion_sources(fused), "clean": None}


def rebuild_p4_cleaning(madi: Path) -> pd.DataFrame:
    """Run P4's published cleaning script (unchanged) in a temporary folder; return its cleaned values."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "work"
        (work / "state").mkdir(parents=True)
        for script in (madi / P4_DIR / "code").glob("*.py"):
            shutil.copy(script, work / script.name)
        (Path(tmp) / "task").symlink_to((madi / TASK_SUBDIR).resolve())
        subprocess.run(
            [sys.executable, str(work / "s2_normalize.py")], check=True, capture_output=True, cwd=tmp
        )
        norm = pd.read_csv(work / "state" / "norm.csv", dtype=str)
    return _long(norm, "id")


def load_p4(madi: Path) -> dict:
    fused = load_table(madi / P4_DIR / "fused.csv")
    membership = load_table(madi / P4_DIR / "membership.csv")
    return {
        "name": "P4 (Claude Code)",
        "fused": fused,
        "rows": _rows_from_membership(membership),
        "clean": rebuild_p4_cleaning(madi),
    }


def load_ours(run_dir: Path, label: str = "Ours (tuned)") -> dict:
    fused = load_table(run_dir / "fused.csv")
    membership = load_table(run_dir / "membership.csv")
    cands = pd.read_csv(run_dir / "candidates.csv", dtype=str)
    if (
        "fusion_value" in cands.columns
    ):  # the value fusion used (GICS for weak industry labels), not the app's view
        cands["value"] = cands["fusion_value"]
    return {
        "name": label,
        "fused": fused,
        "rows": _rows_from_membership(membership),
        "clean": cands[["record_id", "attribute", "value"]],
    }


# ---------------------------------------------------------------- analysis


def _index(long: pd.DataFrame | None) -> dict[tuple[str, str], list[str]]:
    idx: dict[tuple[str, str], list[str]] = defaultdict(list)
    if long is not None:
        for r, a, v in zip(long["record_id"], long["attribute"], long["value"], strict=False):
            idx[(r, a)].append(v)
    return idx


def analyse(
    pipeline: dict, gold: pd.DataFrame, gold_members: dict[str, list[str]], raw_idx: dict, scorer: MadiScorer
) -> pd.DataFrame:
    fused = (
        pipeline["fused"]
        .drop_duplicates("_id")
        .set_index(pipeline["fused"]["_id"].astype(str).drop_duplicates())
    )
    rows = pipeline["rows"]
    rec2row = {r: row for row, recs in rows.items() for r in recs}
    clean_idx = _index(pipeline["clean"])
    has_clean = pipeline["clean"] is not None

    def strict(records, attr, gv, idx):
        return any(scorer.is_correct(attr, v, gv) for r in records for v in idx.get((r, attr), []))

    def loose(records, attr, gv):
        return any(lenient_match(attr, v, gv) for r in records for v in raw_idx.get((r, attr), []))

    out = []
    for g in gold.itertuples(index=False):
        row = rec2row.get(str(g.anchor_id))
        value = None
        if row is not None and row in fused.index and g.attribute in fused.columns:
            v = fused.at[row, g.attribute]
            value = None if pd.isna(v) or str(v).strip() == "" else v
        if scorer.is_correct(g.attribute, value, g.gold_value):
            cat = "correct"
        elif row is None:
            cat = "cluster_error"
        else:
            ours = set(rows.get(row, []))
            missed = set(gold_members.get(str(g.gold_id), [])) - ours
            if has_clean:
                if strict(ours, g.attribute, g.gold_value, clean_idx):
                    cat = "wrong_candidate" if value is not None else "empty_output"
                elif strict(missed, g.attribute, g.gold_value, clean_idx) or loose(
                    missed, g.attribute, g.gold_value
                ):
                    cat = "cluster_error"
                elif loose(ours, g.attribute, g.gold_value):
                    cat = "normalization"
                else:
                    cat = "unrecoverable"
            else:  # no cleaned tables: raw values only
                if loose(ours, g.attribute, g.gold_value):
                    cat = "fusion_or_cleaning" if value is not None else "empty_output"
                elif loose(missed, g.attribute, g.gold_value):
                    cat = "cluster_error"
                else:
                    cat = "unrecoverable"
        out.append(
            {
                "pipeline": pipeline["name"],
                "anchor_id": g.anchor_id,
                "attribute": g.attribute,
                "gold_value": g.gold_value,
                "fused_value": value,
                "category": cat,
            }
        )
    return pd.DataFrame(out)


def summarize(cells: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    summary = pd.crosstab(cells["pipeline"], cells["category"], normalize="index").reindex(
        columns=[c for c in CATEGORIES if c in set(cells["category"])], fill_value=0.0
    )
    summary.insert(0, "accuracy", summary.pop("correct") if "correct" in summary else 0.0)
    by_attr = pd.crosstab(
        [cells["pipeline"], cells["attribute"]], cells["category"], normalize="index"
    ).reindex(columns=[c for c in CATEGORIES if c in set(cells["category"])], fill_value=0.0)
    return summary, by_attr


def examples(cells: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """Up to n wrong values, taken round-robin over error categories (different attributes first), deterministic."""
    wrong = cells[cells["category"] != "correct"].sort_values(
        ["category", "attribute", "pipeline", "anchor_id"]
    )
    per_cat = {
        c: g.drop_duplicates("attribute").to_dict("records") for c, g in wrong.groupby("category", sort=True)
    }
    picked: list[dict] = []
    while len(picked) < n and any(per_cat.values()):
        for c in list(per_cat):
            if per_cat[c] and len(picked) < n:
                picked.append(per_cat[c].pop(0))
    return pd.DataFrame(picked, columns=cells.columns)


def run(madi_full: Path, bench: Path, ours: list[tuple[str, Path]], out: Path) -> pd.DataFrame:
    scorer = MadiScorer()
    gold = gold_cells(bench, "validation")
    gm = gold_membership(bench, "validation")
    gold_members = gm.groupby("cluster_id")["record_id"].apply(list).to_dict()
    raw_idx = _index(_long(raw_tables(bench), "record_id"))
    pipelines = [load_p1(madi_full), load_p3(madi_full), load_p4(madi_full)]
    pipelines += [load_ours(path, label) for label, path in ours]
    cells = pd.concat([analyse(p, gold, gold_members, raw_idx, scorer) for p in pipelines], ignore_index=True)
    out.mkdir(parents=True, exist_ok=True)
    summary, by_attr = summarize(cells)
    cells.to_csv(out / "error_cells.csv", index=False)
    summary.to_csv(out / "error_summary.csv")
    by_attr.to_csv(out / "error_by_attribute.csv")
    examples(cells).to_csv(out / "error_examples.csv", index=False)
    log.info("\n%s", summary.round(3).to_string())
    return cells


def cli(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--madi-full", required=True, help="full MaDI-Bench clone (stored outputs of P1, P3, P4)")
    ap.add_argument("--bench", default="/data/raw/madi", help="MaDI-Bench inputs (gold, raw sources)")
    ap.add_argument(
        "--ours",
        nargs="*",
        default=[],
        metavar="LABEL=RUN_DIR",
        help="our fusion runs to include, e.g. 'Ours, P1 clusters=../../data/runs/<run_id>'",
    )
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    ours = [
        (a.split("=", 1)[0], Path(a.split("=", 1)[1])) if "=" in a else (f"Ours ({Path(a).name})", Path(a))
        for a in args.ours
    ]
    run(Path(args.madi_full), Path(args.bench), ours, Path(args.out))


if __name__ == "__main__":
    cli()
