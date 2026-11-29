import pandas as pd

from fusion_engine.error_analysis import categorize


def row(correct, in_ours, chosen="x", in_gold_cluster=False, in_raw=False):
    return {
        "correct": correct,
        "gold_in_candidates": in_ours,
        "chosen_value": chosen,
        "gold_in_gold_cluster": in_gold_cluster,
        "gold_in_raw": in_raw,
        "attribute": "name",
    }


def test_categories_in_order():
    cells = pd.DataFrame(
        [
            row(True, True),
            row(False, True),
            row(False, True, chosen=None),
            row(False, False, in_gold_cluster=True),
            row(False, False, in_raw=True),
            row(False, False),
        ]
    )
    assert list(categorize(cells, "pipeline")) == [
        "correct",
        "wrong_candidate",
        "empty_output",
        "cluster_error",
        "normalization",
        "unrecoverable",
    ]
    # on gold clusters there is no cluster error
    assert categorize(cells, "gold").iloc[3] == "unrecoverable"
