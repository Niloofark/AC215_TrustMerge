"""Tests for agreement.values_agree (same fact) and agreement.backing (sources a value can credit)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from trustmerge_api.agreement import backing, is_missing, values_agree

SRC = Path(__file__).resolve().parents[1] / "src"


class TestValuesAgree:
    @pytest.mark.parametrize(
        "attribute,a,b,expected",
        [
            ("name", "JPMorgan Chase", "jpmorgan chase", True),
            ("name", "Chase, JPMorgan", "JPMorgan Chase", True),  # word order ignored
            ("name", "JPMorgan Chase", "Chase Aircraft", False),
            ("city", "São Paulo", "sao paulo", True),  # accent folding
            ("assets", "100", "101.9", True),  # 1.9 % apart
            ("assets", "100", "102.1", False),  # 2.1 % apart
            ("revenue", "1,000,000", "1000000", True),  # thousands separators
            ("founded", "1921-01-01", "1921-12-31", True),
            ("founded", "1921-01-01", "1925-01-01", False),
            ("industry", "Major Banks", "major banks", True),
            ("industry", "Major Banks", "Banks", False),
            ("keypeople", "Jamie Dimon|Marianne Lake", "marianne lake; JAMIE DIMON", True),
            ("keypeople", "Jamie Dimon", "Jamie Dimon|Marianne Lake", False),
            ("unknown_attr", " X ", "x", True),  # default rule: identical after trim + casefold
        ],
    )
    def test_rules(self, attribute, a, b, expected):
        assert values_agree(attribute, a, b) is expected

    @pytest.mark.parametrize("missing", [None, "", "  ", "nan", "None", "null"])
    def test_missing_never_agrees(self, missing):
        assert values_agree("name", missing, missing) is False
        assert is_missing(missing)

    def test_non_numeric_revenue_falls_back_to_text(self):
        assert values_agree("revenue", "n/a", "N/A") is True
        assert values_agree("revenue", "n/a", "100") is False


# Smiths Group in the MaDI-Bench validation gold: fusion combines the founders the sources list.
SMITH = '["Samuel Smith (watchmaker)"]'
BRADSHAW = '["Candace Bradshaw"]'
COMBINED = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]'


class TestBacking:
    """Which source values a value can credit as its sources (provenance, not confidence)."""

    @pytest.mark.parametrize(
        "values,target,expected",
        [
            ([SMITH, BRADSHAW], COMBINED, [True, True]),  # together they give every name
            ([COMBINED, SMITH], COMBINED, [True, True]),
            ([SMITH, '["Ada Lovelace"]'], COMBINED, [False, False]),  # Candace Bradshaw comes from no source
            ([SMITH, SMITH], '["Samuel Smith (watchmaker)", "Bogus Person"]', [False, False]),
            ([COMBINED], SMITH, [False]),  # the source lists a name the value drops
            (["[]", SMITH], SMITH, [False, True]),  # an empty list backs nothing
            (["[]"], "[]", [True]),  # but it still agrees with an empty list, as before
            (["Samuel Smith (watchmaker)|Candace Bradshaw"], COMBINED, [True]),  # other list spellings
        ],
    )
    def test_key_people_lists_back_a_value_they_make_up_together(self, values, target, expected):
        assert backing("keypeople", values, target) == expected

    def test_a_reviewer_edit_with_a_new_name_credits_no_source(self):
        edited = '["Samuel Smith (watchmaker)", "Candace Bradshaw", "Andrew Reynolds Smith"]'
        assert backing("keypeople", [SMITH, BRADSHAW], edited) == [False, False]

    def test_key_people_are_still_the_same_value_only_as_the_same_list(self):
        # Confidence, grouping options and validating an accept need the same list, not a part of it.
        assert values_agree("keypeople", SMITH, COMBINED) is False

    @pytest.mark.parametrize(
        "attribute,values,target,expected",
        [
            ("assets", ["100", "102.1"], "101.9", [True, True]),  # each within 2 % of the target
            ("assets", ["100", "104"], "101.9", [True, False]),
            ("name", ["Acme", "Acme Corp"], "Acme Corp", [False, True]),  # no part-of rule outside key people
        ],
    )
    def test_other_attributes_use_their_agreement_rule(self, attribute, values, target, expected):
        assert backing(attribute, values, target) == expected

    def test_missing_values_back_nothing(self):
        assert backing("keypeople", ["", None], COMBINED) == [False, False]
        assert backing("keypeople", [SMITH], "") == [False]


def test_key_people_names_compare_the_same_in_every_process():
    # A name's words were joined in set order, which changes with the hash seed, so the same
    # lists could match in one process and not in the next.
    code = (
        "from trustmerge_api.agreement import values_agree; "
        "print(values_agree('keypeople', "
        "'Wells William Fargo|Henry Wells', 'William Fargo Wells|Henry Wells'))"
    )
    results = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": str(SRC)},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for seed in range(8)
    }
    assert results == {"True"}
