import csv
from pathlib import Path

import pandas as pd
import pytest

from fusion_engine.baseline import fuse_one, RuleChoice
from fusion_engine.industry import MAP_PATH, for_app, load_map, map_industry_candidates, to_gics
from fusion_engine.rules import Candidate


def gics_industries() -> set[str] | None:
    repo = Path(__file__).resolve().parents[3]
    p = repo / "data/raw/madi/use cases/companies/base/input/schemamatching/GICS_Industry_Taxonomy.csv"
    if not p.is_file():
        return None
    with open(p, encoding="utf-8") as f:
        return {r["Industry Name"] for r in csv.DictReader(f)}


def test_every_target_is_a_gics_industry():
    industries = gics_industries()
    targets = {t for t, _ in load_map().values()}
    assert targets
    if industries is not None:
        assert targets <= industries, targets - industries


def test_mapping_rules():
    table = load_map()
    industries = {"Banks", "Insurance"}
    sub = {"life & health insurance": "Insurance"}
    assert to_gics("Banks", industries, sub, table) == ("Banks", "exact")
    assert to_gics("Life & Health Insurance", industries, sub, table) == ("Insurance", "subindustry")
    assert to_gics("Major Banks", industries, sub, table) == ("Banks", "table")
    assert to_gics("Internet", industries, sub, table)[1] == "ambiguous"
    assert to_gics("Retail", industries, sub, table) == ("Retail", "none")      # vague: unchanged


CANDS = pd.DataFrame({"attribute": ["industry", "industry", "name"],
                      "value": ["Regional Banks", "Internet", "Regional Banks"]})


@pytest.mark.parametrize("mode, values, weak", [
    ("flagged", ["Banks", "Interactive Media & Services", "Regional Banks"], [False, True, False]),
    ("all", ["Banks", "Interactive Media & Services", "Regional Banks"], [False, False, False]),
    ("clear", ["Banks", "Internet", "Regional Banks"], [False, False, False]),
    ("none", ["Regional Banks", "Internet", "Regional Banks"], [False, False, False]),
])
def test_modes(mode, values, weak):
    out = map_industry_candidates(CANDS, mode=mode)
    assert list(out["value"]) == values and list(out["weak"]) == weak
    assert list(out["raw_value"]) == list(CANDS["value"])


def test_flagged_value_is_shown_raw_to_the_app_and_never_counts_as_agreement():
    mapped = map_industry_candidates(CANDS, mode="flagged")
    out = for_app(mapped)
    assert list(out["value"])[:2] == ["Banks", "Internet"]
    assert list(out["fusion_value"]) == list(mapped["value"])  # what the error analysis reads
    ambiguous = [Candidate("Interactive Media & Services", "dbpedia", weak=True),
                 Candidate("Interactive Media & Services", "forbes")]
    d = fuse_one("r", "c", "industry", ambiguous, RuleChoice("voting"))
    assert d.chosen_value == "Interactive Media & Services" and d.supporting_sources == ["forbes"]
    assert MAP_PATH.is_file()
