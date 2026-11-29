"""Map industry labels to GICS Industry Names before fusion.

Ingestion keeps labels that are not exact GICS names ("Major Banks", "Automotive industry"), so sources look
like they disagree when they state the same industry, and the gold (GICS Industry level) is never matched.
Order: label already a GICS Industry Name -> kept ("exact"); a GICS Sub-Industry Name -> its Industry
("subindustry"); in resources/industry_to_gics.csv -> mapped ("table", or "ambiguous" for broad labels);
otherwise kept unchanged ("none").

Modes (--industry-map):
    flagged  (default) map every label, but a value that only comes from an ambiguous mapping does not count as
             agreement, so it can be chosen but not auto-accepted; candidates.csv shows its original label
    all      map every label, ambiguous ones count like clear ones
    clear    map clear labels only; ambiguous labels stay unmapped
    none     no mapping (before/after comparisons)
"""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

import pandas as pd

MAP_PATH = Path(__file__).parent / "resources" / "industry_to_gics.csv"
MODES = ("flagged", "all", "clear", "none")


@lru_cache(maxsize=4)
def load_map(path: str = str(MAP_PATH)) -> dict[str, tuple[str, bool]]:
    """label (casefolded) -> (GICS industry, ambiguous?)."""
    with open(path, encoding="utf-8") as f:
        return {
            row["label"].strip().casefold(): (row["gics_industry"], row.get("ambiguous", "no") == "yes")
            for row in csv.DictReader(f)
        }


def load_taxonomy(path: str | Path | None) -> tuple[set[str], dict[str, str]]:
    """(GICS Industry Names, sub-industry name -> industry name). Empty when no taxonomy file is given."""
    if not path or not Path(path).is_file():
        return set(), {}
    return read_taxonomy(str(path))


@lru_cache(maxsize=4)
def read_taxonomy(path: str) -> tuple[set[str], dict[str, str]]:
    """The taxonomy file, read once per path (fusion-serve maps every /predict request with it). Callers only read
    the result, so the cached objects are shared."""
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return {r["Industry Name"] for r in rows}, {
        r["Sub-Industry Name"].casefold(): r["Industry Name"] for r in rows
    }


def to_gics(
    label: str, industries: set[str], sub_to_industry: dict[str, str], table: dict[str, tuple[str, bool]]
) -> tuple[str, str]:
    """(GICS industry or the original label, how it was mapped)."""
    text = str(label).strip()
    if text in industries:
        return text, "exact"
    key = text.casefold()
    if key in sub_to_industry:
        return sub_to_industry[key], "subindustry"
    if key in table:
        target, ambiguous = table[key]
        return target, "ambiguous" if ambiguous else "table"
    return text, "none"


def map_industry_candidates(
    cands: pd.DataFrame, taxonomy_path: str | Path | None = None, mode: str = "flagged"
) -> pd.DataFrame:
    """Candidates with industry values mapped to GICS.

    Adds `raw_value` (the source's original value), `industry_mapping` (exact/subindustry/table/ambiguous/none,
    empty for other attributes) and `weak` (True: the value must not count as agreement)."""
    if mode not in MODES:
        raise ValueError(f"unknown industry-map mode {mode!r}; choose from {MODES}")
    out = cands.copy()
    out["raw_value"] = out["value"]
    out["industry_mapping"] = ""
    out["weak"] = False
    if mode == "none":
        return out
    industries, sub = load_taxonomy(taxonomy_path)
    table = load_map()
    mask = out["attribute"] == "industry"
    mapped = out.loc[mask, "value"].map(lambda v: to_gics(v, industries, sub, table))
    values, kinds = mapped.map(lambda t: t[0]), mapped.map(lambda t: t[1])
    if mode == "clear":  # ambiguous labels stay as the source wrote them
        values = values.where(kinds != "ambiguous", out.loc[mask, "raw_value"])
    out.loc[mask, "value"] = values
    out.loc[mask, "industry_mapping"] = kinds
    if mode == "flagged":
        out.loc[mask, "weak"] = kinds == "ambiguous"
    return out


def for_app(cands: pd.DataFrame) -> pd.DataFrame:
    """The candidate table written to candidates.csv: a weak (ambiguously mapped) value is shown as the source
    wrote it, so the app does not count it as agreement either. `fusion_value` keeps the value fusion used
    (the GICS industry), which the error analysis reads. The API reads it too: it shows the source behind the
    mapped value and uses the model's score for it, but a weak label still does not count as agreement."""
    out = cands.copy()
    out["fusion_value"] = out["value"]
    if "weak" in out.columns:
        out.loc[out["weak"].astype(bool), "value"] = out.loc[out["weak"].astype(bool), "raw_value"]
    return out
