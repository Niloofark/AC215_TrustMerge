import pandas as pd

from fusion_engine.error_report import analyse, summarize
from fusion_engine.scoring import MadiScorer

GOLD = pd.DataFrame(
    [
        ("F1", "g1", "city", "Wolfsburg"),
        ("F1", "g1", "founded", "1937-01-01"),
        ("F1", "g1", "industry", "Banks"),
        ("F1", "g1", "assets", "1000"),
        ("F2", "g2", "city", "Paris"),
    ],
    columns=["anchor_id", "gold_id", "attribute", "gold_value"],
)
MEMBERS = {"g1": ["F1", "D1", "C1"], "g2": ["F2"]}
RAW = {("D1", "founded"): ["1937"], ("F1", "industry"): ["Major Banks"], ("C1", "city"): ["Wolfsburg"]}


def test_categories():
    pipeline = {
        "name": "toy",
        "fused": pd.DataFrame(
            {
                "_id": ["r1"],
                "city": ["Berlin"],
                "founded": ["1937-01-01"],
                "industry": ["Major Banks"],
                "assets": ["5"],
            }
        ),
        "rows": {"r1": ["F1", "D1"]},  # C1 (with the right city) was missed
        "clean": pd.DataFrame(
            {
                "record_id": ["F1", "D1"],
                "attribute": ["industry", "founded"],
                "value": ["Major Banks", "1937-01-01"],
            }
        ),
    }
    cells = analyse(pipeline, GOLD, MEMBERS, RAW, MadiScorer())
    got = dict(zip(cells["attribute"] + "@" + cells["anchor_id"], cells["category"], strict=False))
    assert got["founded@F1"] == "correct"
    assert got["city@F1"] == "cluster_error"  # right value only in the missed record
    assert got["industry@F1"] == "normalization"  # raw label close, cleaned label wrong
    assert got["assets@F1"] == "unrecoverable"
    assert got["city@F2"] == "cluster_error"  # entity not produced
    summary, by_attr = summarize(cells)
    assert abs(summary.loc["toy", "accuracy"] - 0.2) < 1e-9 and not by_attr.empty
