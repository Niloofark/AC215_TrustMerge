"""Features for the confidence model (fusion_engine.features) on small hand-made clusters."""

import pandas as pd
import pytest

from fusion_engine.features import (
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    ID_COLUMNS,
    SchemaChecks,
    add_labels,
    build_features,
)

FORBES = "http://www.forbes.com/companies/volkswagen/"
DBPEDIA = "http://dbpedia.org/resource/Volkswagen"
DBPEDIA_2 = "http://dbpedia.org/resource/Volkswagen_Group"
FULLCONTACT = "fullcontact_7"

SCHEMA = {
    "properties": {
        "founded": {"x-pydi-consistency": {"minimumDate": "1700-01-01", "maximumDate": "2016-12-31"}},
        "assets": {"minimum": 0, "maximum": 4_000_000_000_000},
        "revenue": {"minimum": 0, "maximum": 1_000_000_000_000},
        "keypeople": {"minItems": 1, "maxItems": 20},
        "city": {"minLength": 1, "maxLength": 128},
    }
}
CHECKS = SchemaChecks(SCHEMA, countries={"Germany", "United States"}, industries={"Automobiles", "Banks"})


def cand(attribute, record_id, source, value, date="2014-01-01", prob="", weak="False"):
    return {
        "cluster_id": "c1",
        "attribute": attribute,
        "record_id": record_id,
        "source": source,
        "value": value,
        "source_date": date,
        "match_probability": prob,
        "weak": weak,
    }


@pytest.fixture
def cands():
    return pd.DataFrame(
        [
            cand("city", FORBES, "forbes", "Wolfsburg", "2013-12-31", "0.98"),
            cand("city", DBPEDIA, "dbpedia", "wolfsburg", "2014-04-30", "0.90"),
            cand("city", DBPEDIA_2, "dbpedia", "Wolfsburg", "2014-04-30", "0.80"),  # same source twice
            cand("city", FULLCONTACT, "fullcontact", "Berlin", "2014-06-01", "0.70"),
            cand("country", FORBES, "forbes", "Germany", "2013-12-31", "0.98"),
            cand("assets", FORBES, "forbes", "446900000000", "2013-12-31", "0.98"),
            cand("assets", DBPEDIA, "dbpedia", "446900", "2014-04-30", "0.90"),  # wrong scale
            cand("revenue", FORBES, "forbes", "261600000000", "2013-12-31", "0.98"),
            cand("revenue", DBPEDIA, "dbpedia", "261600000000", "2014-04-30", "0.90"),
            cand("industry", FORBES, "forbes", "Automobiles", "2013-12-31", "0.98"),
            cand("industry", DBPEDIA, "dbpedia", "Automobiles", "2014-04-30", "0.90", weak="True"),
            cand("name", FULLCONTACT, "fullcontact", "VolkswagenÃ© AG", "2014-06-01", "0.70"),
        ]
    )


def row(feats, attribute, record_id):
    hit = feats[(feats["attribute"] == attribute) & (feats["record_id"] == record_id)]
    assert len(hit) == 1
    return hit.iloc[0]


def test_columns_and_one_row_per_candidate(cands):
    feats = build_features(cands, CHECKS)
    assert list(feats.columns) == ID_COLUMNS + FEATURE_COLUMNS + CATEGORICAL_FEATURES
    assert len(feats) == len(cands)
    assert feats[FEATURE_COLUMNS].notna().all().all()


def test_sources_are_counted_not_records(cands):
    feats = build_features(cands, CHECKS)
    wolfsburg, berlin = row(feats, "city", FORBES), row(feats, "city", FULLCONTACT)
    assert wolfsburg["n_sources"] == 3 and wolfsburg["n_records"] == 4 and wolfsburg["dup_source"] == 1
    assert wolfsburg["n_agree_sources"] == 2  # forbes + dbpedia (two dbpedia records are one vote)
    assert wolfsburg["agree_share"] == pytest.approx(2 / 3)
    assert berlin["n_agree_sources"] == 1 and berlin["unanimous"] == 0
    assert wolfsburg["n_distinct_values"] == 2


def test_unanimous_and_single_source(cands):
    feats = build_features(cands, CHECKS)
    revenue = row(feats, "revenue", FORBES)
    assert revenue["unanimous"] == 1 and revenue["single_source"] == 0
    country = row(feats, "country", FORBES)
    assert country["single_source"] == 1 and country["unanimous"] == 0


def test_weak_industry_label_does_not_count_as_agreement(cands):
    feats = build_features(cands, CHECKS)
    assert row(feats, "industry", FORBES)["n_agree_sources"] == 1
    assert row(feats, "industry", DBPEDIA)["industry_weak"] == 1


def test_recency_gap_counts_days_to_the_newest_source(cands):
    feats = build_features(cands, CHECKS)
    assert row(feats, "city", FULLCONTACT)["recency_gap_days"] == 0
    assert (
        row(feats, "city", FORBES)["recency_gap_days"]
        == (pd.Timestamp("2014-06-01") - pd.Timestamp("2013-12-31")).days
    )


def test_money_scale_clues(cands):
    feats = build_features(cands, CHECKS)
    small = row(feats, "assets", DBPEDIA)
    assert small["money_log_dev"] > 2  # six orders of magnitude apart; the median sits halfway
    assert small["money_ratio_bad"] == 1  # revenue 2.6e11 / assets 4.5e5 is impossible
    assert row(feats, "assets", FORBES)["money_ratio_bad"] == 0
    assert row(feats, "city", FORBES)["money_log_dev"] == 0


def test_garbled_text_is_flagged(cands):
    feats = build_features(cands, CHECKS)
    assert row(feats, "name", FULLCONTACT)["garbled"] == 1
    assert row(feats, "city", FORBES)["garbled"] == 0


def test_match_probabilities(cands):
    feats = build_features(cands, CHECKS)
    r = row(feats, "city", FULLCONTACT)
    assert r["has_match_prob"] == 1 and r["match_prob"] == pytest.approx(0.70)
    assert r["match_prob_min"] == pytest.approx(0.70)
    assert r["cluster_size"] == 4 and r["cluster_n_sources"] == 3


def test_gold_clusters_without_match_probabilities_get_one():
    feats = build_features(pd.DataFrame([cand("city", FORBES, "forbes", "Wolfsburg")]), CHECKS)
    assert feats.loc[0, "has_match_prob"] == 0
    assert feats.loc[0, ["match_prob", "match_prob_min", "match_prob_mean"]].tolist() == [1.0, 1.0, 1.0]


def test_cluster_size_comes_from_membership_when_given(cands):
    membership = pd.DataFrame(
        {
            "record_id": [FORBES, DBPEDIA, DBPEDIA_2, FULLCONTACT, "fullcontact_8"],
            "source": ["forbes", "dbpedia", "dbpedia", "fullcontact", "fullcontact"],
            "cluster_id": ["c1"] * 5,
        }
    )
    assert build_features(cands, CHECKS, membership).loc[0, "cluster_size"] == 5


def test_fusion_value_is_the_value_scored():
    df = pd.DataFrame([{**cand("industry", FORBES, "forbes", "Major Banks"), "fusion_value": "Banks"}])
    feats = build_features(df, CHECKS)
    assert feats.loc[0, "value"] == "Banks" and feats.loc[0, "valid"] == 1


@pytest.mark.parametrize(
    "attribute, value, ok",
    [
        ("country", "Germany", True),
        ("country", "Germania", False),
        ("industry", "Banks", True),
        ("industry", "Major Banks", False),
        ("founded", "1937-01-01", True),
        ("founded", "1650-01-01", False),
        ("founded", "2020-01-01", False),
        ("assets", "446900000000", True),
        ("assets", "-5", False),
        ("revenue", "5000000000000", False),
        ("keypeople", '["Ferdinand Porsche"]', True),
        ("keypeople", "[]", False),
        ("city", "Wolfsburg", True),
        ("city", "12345", False),
        ("city", "", False),
    ],
)
def test_schema_checks(attribute, value, ok):
    assert CHECKS.is_valid(attribute, value) is ok


class EqualScorer:
    def is_correct(self, attribute, predicted, gold):
        return str(predicted).casefold() == str(gold).casefold()


def test_labels_only_for_graded_cells(cands):
    membership = pd.DataFrame(
        {
            "record_id": [FORBES, DBPEDIA, DBPEDIA_2, FULLCONTACT],
            "source": ["forbes", "dbpedia", "dbpedia", "fullcontact"],
            "cluster_id": ["c1"] * 4,
        }
    )
    gold = pd.DataFrame(
        {"anchor_id": [FORBES], "gold_id": [FORBES], "attribute": ["city"], "gold_value": ["Wolfsburg"]}
    )
    feats = add_labels(build_features(cands, CHECKS, membership), gold, membership, EqualScorer())
    city = feats[feats["attribute"] == "city"]
    assert city["graded"].tolist() == [1, 1, 1, 1]
    assert city["label"].tolist() == [1, 1, 1, 0]
    others = feats[feats["attribute"] != "city"]
    assert (others["graded"] == 0).all() and others["label"].isna().all()


def test_source_set_lists_the_sources_of_the_cell(cands):
    feats = build_features(cands, CHECKS)
    assert row(feats, "city", FORBES)["source_set"] == "dbpedia+forbes+fullcontact"
    assert row(feats, "country", FORBES)["source_set"] == "forbes"
