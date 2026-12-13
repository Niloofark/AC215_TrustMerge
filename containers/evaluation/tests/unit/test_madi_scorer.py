"""The vendored MaDI-Bench scorer's rules for companies: they decide whether each fused value counts as correct, so
every accuracy and error bound we report rests on them. The files are byte-identical to the benchmark
(test_madi_vendored.py); these tests pin down how they behave on the cases our values hit."""

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from trustmerge_eval._madi import fusion_gold as g
from trustmerge_eval._madi import fusion_rules as r
from trustmerge_eval._madi import fusion_score as s


@pytest.mark.parametrize("value", [None, float("nan"), [], (), np.array([]), np.array([np.nan])])
def test_missing_values(value):
    assert r.is_missing(value)


@pytest.mark.parametrize("value", ["", "x", 0, [1], np.array([1.0])])
def test_values_that_are_not_missing(value):
    assert not r.is_missing(value)  # the empty string reaches the comparator


@pytest.mark.parametrize("value", [None, float("nan"), "", "  ", "NaN", "none"])
def test_blank_values_for_the_newer_comparators(value):
    assert r._blank(value)


def test_a_number_is_not_blank():
    assert not r._blank(0) and not r._blank("0")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('["Ann", "Bo"]', ["Ann", "Bo"]),
        ("['Ann', 'Bo']", ["Ann", "Bo"]),
        ("Ann | Bo", ["Ann", "Bo"]),
        ("Ann; Bo;", ["Ann", "Bo"]),
        ("Ann", "Ann"),
        ("[not a list", "[not a list"),
        ("[1, 2", "[1, 2"),
    ],
)
def test_list_literals_are_read_in_every_form(text, expected):
    assert r.parse_list_literal(text) == expected


def test_non_strings_pass_through_list_parsing():
    assert r.parse_list_literal(5) == 5


# ---- name, country, city: tokens must match exactly (case and punctuation ignored)


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [
        ("Royal Dutch Shell", "royal dutch shell", True),
        ("Shell, Royal Dutch", "Royal Dutch Shell", True),  # word order does not matter
        ("BP P.l.c.", "BP", False),  # a legal suffix is a different name: normalization must remove it
        ("New York", "New York City", False),
        (None, None, True),
        (None, "Paris", False),
        ("...", "!!!", True),  # no words on either side
        ("...", "Paris", False),
        (["a", "b"], ["b", "a"], True),
        (["a"], "a", True),
        ("a", ["a", "b"], False),
    ],
)
def test_tokenized_match(fused, gold, ok):
    assert r.tokenized_match(fused, gold) is ok


def test_a_lower_tokenized_threshold_allows_overlap():
    assert r.tokenized_match("Deutsche Telekom AG", "Deutsche Telekom", threshold=0.5)


# ---- founded: only the year counts


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [
        ("1921-01-01", "1921-12-31", True),
        ("1921", "1921-06-01", True),
        (datetime(1921, 5, 1), date(1921, 1, 1), True),
        (pd.Timestamp("1921-05-01"), "1921", True),
        ("1921-01-01", "1922-01-01", False),
        ("not a date", "1921", False),
        (None, None, True),
        ("1921", None, False),
    ],
)
def test_year_only_match(fused, gold, ok):
    assert r.year_only_match(fused, gold) is ok


# ---- revenue and assets: within 2% of the larger value


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [
        (100.0, 98.0, True),
        (100.0, 97.9, False),
        ("1.0e9", "1.019e9", True),
        (0, 0, True),
        (0, 1, False),
        ("n/a", "n/a", True),  # not numbers: compared as text
        ("n/a", "12", False),
        ("", "", True),
        ("", 5, False),
    ],
)
def test_relative_tolerance_match(fused, gold, ok):
    assert r.relative_tolerance_match(fused, gold, tolerance=0.02) is ok


# ---- keypeople: the same set of people, accents and case folded


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [
        ('["José Ángel", "Anna Berg"]', "anna berg | jose angel", True),
        (["Anna Berg"], ["Anna Berg", "Bo Li"], False),  # a missing person fails
        (["Anna Berg", "Bo Li"], ["Anna Berg"], False),  # so does an extra one
        ("Anna Berg", "Anna Berg", True),
        ("", "Anna Berg", False),
        ("Anna Berg", None, False),  # an empty gold set never passes
    ],
)
def test_folded_person_set_equality(fused, gold, ok):
    assert r.folded_person_set_equality(fused, gold) is ok


# ---- industry: exact


def test_industry_must_be_exactly_the_gold_label():
    assert r.exact_match("Banks", "Banks") and not r.exact_match("banks", "Banks")


# ---- the PyDI base comparators other parts may use


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [
        (1.0, 1.005, True),
        (1.0, 1.02, False),
        ("x", " x ", True),
        ("x", "y", False),
        (None, None, True),
        (1, None, False),
    ],
)
def test_numeric_tolerance_match(fused, gold, ok):
    assert r.numeric_tolerance_match(fused, gold) is ok


@pytest.mark.parametrize(
    ("fused", "gold", "ok"),
    [([1, 2], (2, 1), True), ([1], [1, 2], False), ("a", "a", True), (None, None, True), ("a", None, False)],
)
def test_set_equality_match(fused, gold, ok):
    assert r.set_equality_match(fused, gold) is ok


def test_epsilon_tolerance_repairs_the_floating_point_boundary():
    assert not r.numeric_tolerance_match(7.8, 8.0, tolerance=0.2)
    assert r.epsilon_tolerance_match(7.8, 8.0, tolerance=0.2)


# ---- the companies table


def test_the_companies_table_uses_these_comparators():
    table = {row["attribute"]: row for row in r.describe("companies")}
    assert {a: row["comparator"] for a, row in table.items()} == {
        "name": "tokenized_match",
        "revenue": "relative_tolerance_match",
        "assets": "relative_tolerance_match",
        "keypeople": "folded_person_set_equality",
        "founded": "year_only_match",
        "country": "tokenized_match",
        "city": "tokenized_match",
        "industry": "exact_match",
    }
    assert table["revenue"]["tolerance"] == table["assets"]["tolerance"] == 0.02


def test_comparator_for_binds_the_tolerance_and_defaults_to_exact():
    revenue = r.comparator_for("companies", "revenue")
    assert revenue(100, 98.5) and not revenue(100, 97)
    assert r.comparator_for("companies", "no such attribute") is r.exact_match


def test_an_unknown_domain_is_refused():
    with pytest.raises(ValueError, match="unknown domain"):
        r.rules_for("cars")


def test_every_domain_has_a_table():
    assert set(r.DOMAINS) >= {"companies", "music", "games", "products", "papers"}
    assert all(r.describe(d) for d in r.DOMAINS)


# ---- the scorer refuses a submission it cannot anchor to the gold, instead of scoring it as all wrong


def test_a_table_that_already_has_anchors_keeps_only_the_anchored_rows():
    fused = pd.DataFrame({"_id": ["c1", "c2"], s.ANCHOR_ID: ["a1", None]})
    assert list(s.derive_submission_anchor(fused, "companies")["_id"]) == ["c1"]


def test_a_table_without_ids_is_refused():
    with pytest.raises(s.SubmissionError, match="_id"):
        s.derive_submission_anchor(pd.DataFrame({"name": ["Acme"]}), "companies")


def test_a_membership_table_without_its_columns_is_refused():
    fused = pd.DataFrame({"_id": ["c1"]})
    membership = pd.DataFrame({"record_id": ["r1"], "cluster_id": ["c1"]})
    with pytest.raises(s.SubmissionError, match="source"):
        s.derive_submission_anchor(fused, "companies", membership)


def test_a_table_with_no_way_to_anchor_is_refused():
    with pytest.raises(s.SubmissionError, match="cannot derive"):
        s.derive_submission_anchor(pd.DataFrame({"_id": ["c1"]}), "companies")


def test_records_from_no_anchor_source_are_refused_with_a_hint():
    fused = pd.DataFrame({"_id": ["c1"]})
    membership = pd.DataFrame({"record_id": ["x9"], "source": ["nowhere"], "cluster_id": ["c1"]})
    with pytest.raises(s.SubmissionError, match="no fused row could be anchored"):
        s.derive_submission_anchor(fused, "companies", membership)


# ---- which record a fused company is graded against (its anchor)

FORBES, DBPEDIA, FULLCONTACT = (
    "http://www.forbes.com/companies/acme/",
    "http://dbpedia.org/resource/Acme",
    "fullcontact_9",
)


@pytest.mark.parametrize(
    ("value", "ids"),
    [
        (["a", 1], ["a", "1"]),
        ('["a", "b"]', ["a", "b"]),
        ("['a', 'b']", ["a", "b"]),
        ('["it\'s"]', ["it's"]),
        ("a, b,", ["a", "b"]),
        ("[not, a list", []),
        ('{"a": 1}', ['{"a": 1}']),  # not a list literal: one id
        ("", []),
        ("nan", []),
        (None, []),
    ],
)
def test_member_lists_are_read_in_every_form(value, ids):
    assert g.parse_id_list(value) == ids


def test_forbes_anchors_a_company_before_dbpedia_and_fullcontact():
    assert g.pick_anchor([FULLCONTACT, DBPEDIA, FORBES], "companies") == FORBES
    assert g.pick_anchor([FULLCONTACT, DBPEDIA], "companies") == DBPEDIA
    assert g.pick_anchor(["fullcontact_9", "fullcontact_10"], "companies") == "fullcontact_10"  # smallest id
    assert g.pick_anchor([FORBES, DBPEDIA], "companies", exclude={FORBES}) == DBPEDIA
    assert g.pick_anchor(["x"], "companies") is None
