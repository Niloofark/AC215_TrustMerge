import pandas as pd

from fusion_engine.baseline import (
    fuse_all,
    fused_table,
    group_candidates,
    naive_choices,
    score_cells,
    tune_choices,
)
from fusion_engine.candidates import build_candidates, load_normalized, load_source_dates
from fusion_engine.config import ATTRIBUTES
from fusion_engine.scoring import MadiScorer


def setup(fixtures):
    membership = pd.read_csv(fixtures / "membership.csv", dtype=str)
    pairs = pd.read_csv(fixtures / "pairs.csv", dtype={"record_id_l": str, "record_id_r": str})
    cands = build_candidates(
        membership,
        load_normalized(fixtures / "normalized"),
        load_source_dates(fixtures / "normalized/sources.json"),
        pairs,
    )
    return membership, cands


def test_candidates_format(fixtures):
    _, cands = setup(fixtures)
    assert list(cands.columns) == [
        "cluster_id",
        "attribute",
        "record_id",
        "source",
        "value",
        "source_date",
        "match_probability",
    ]
    assert set(cands["attribute"]) <= set(ATTRIBUTES)
    vw_dbp = cands[(cands.cluster_id == "c_vw") & (cands.source == "dbpedia")]
    assert (vw_dbp["match_probability"] == 0.97).all() and (vw_dbp["source_date"] == "2014-04-30").all()


def test_naive_and_tuned_on_toy_gold(fixtures):
    _, cands = setup(fixtures)
    groups = group_candidates(cands)
    gold = pd.DataFrame(
        [
            ("A1", "g1", "founded", "1921-01-01"),
            ("A1", "g1", "name", "Acme Corporation"),
            ("V1", "g2", "assets", "446900000000"),
            ("V1", "g2", "founded", "1937-01-01"),
        ],
        columns=["anchor_id", "gold_id", "attribute", "gold_value"],
    )
    a2c = {"A1": "c_acme", "V1": "c_vw"}
    s = MadiScorer()
    naive = score_cells(gold, a2c, groups, fuse_all(groups, naive_choices(), "r"), s)
    choices, trials = tune_choices(gold, a2c, groups, s, "r")
    tuned = score_cells(gold, a2c, groups, fuse_all(groups, choices, "r"), s)
    assert len(naive) == 4 and not trials.empty
    # naive (Forbes first) picks the short name "Acme"; tuning picks longest_string and gets all four right
    assert naive["correct"].tolist() == [True, False, True, True]
    assert choices["name"].rule == "longest_string"
    assert tuned["correct"].all()
    assert tuned["gold_in_candidates"].all()


def test_fused_table_columns(fixtures):
    membership, cands = setup(fixtures)
    groups = group_candidates(cands)
    fused = fused_table(fuse_all(groups, naive_choices(), "r"), sorted(membership.cluster_id.unique()))
    assert list(fused.columns) == ["_id", *ATTRIBUTES] and len(fused) == 2
