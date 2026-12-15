"""error_report helpers that need no MaDI-Bench clone: reshaping tables, clusters, the summary and examples."""

import pandas as pd
import pytest

from fusion_engine.error_report import (
    _long,
    _rows_from_fusion_sources,
    _rows_from_membership,
    examples,
    summarize,
)


def test_long_keeps_known_attributes_and_drops_blank_values():
    wide = pd.DataFrame(
        {"id": ["r1", "r2"], "name": ["Acme", "  "], "city": [None, "Boston"], "not_an_attribute": ["a", "b"]}
    )
    out = _long(wide, "id")
    assert sorted(map(tuple, out[["record_id", "attribute", "value"]].values)) == [
        ("r1", "name", "Acme"),
        ("r2", "city", "Boston"),
    ]


def test_clusters_from_fusion_sources_and_from_membership_agree():
    fused = pd.DataFrame({"_id": [1], "_fusion_sources": ["['fullcontact_1', 'fullcontact_2']"]})
    membership = pd.DataFrame({"record_id": ["fullcontact_1", "fullcontact_2"], "cluster_id": [1, 1]})
    assert (
        _rows_from_fusion_sources(fused)
        == _rows_from_membership(membership)
        == {"1": ["fullcontact_1", "fullcontact_2"]}
    )


def cells():
    rows = [
        ("A", "a1", "name", "correct"),
        ("A", "a2", "city", "correct"),
        ("A", "a3", "city", "wrong_candidate"),
        ("A", "a4", "name", "cluster_error"),
        ("B", "b1", "name", "correct"),
        ("B", "b2", "name", "empty_output"),
    ]
    return pd.DataFrame(
        [
            {
                "pipeline": p,
                "anchor_id": a,
                "attribute": attr,
                "gold_value": "g",
                "fused_value": "f",
                "category": c,
            }
            for p, a, attr, c in rows
        ]
    )


def test_summary_puts_accuracy_first_and_rows_sum_to_one():
    summary, by_attr = summarize(cells())
    assert summary.columns[0] == "accuracy"
    assert summary.loc["A", "accuracy"] == pytest.approx(0.5)
    assert summary.loc["B", "accuracy"] == pytest.approx(0.5)
    assert summary.sum(axis=1).tolist() == pytest.approx([1.0, 1.0])
    assert "correct" not in summary.columns  # renamed to accuracy
    assert by_attr.loc[("A", "city"), "wrong_candidate"] == pytest.approx(0.5)


def test_examples_are_wrong_values_round_robin_over_categories():
    picked = examples(cells(), n=2)
    assert len(picked) == 2
    assert "correct" not in set(picked["category"])
    assert len(set(picked["category"])) == 2  # one from each category before a second from any
    assert list(picked.columns) == list(cells().columns)
    assert examples(cells(), n=10)["category"].tolist() == [
        "cluster_error",
        "empty_output",
        "wrong_candidate",
    ]
