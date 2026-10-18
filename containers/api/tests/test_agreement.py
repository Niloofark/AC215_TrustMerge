"""Tests for agreement.values_agree, the per-attribute equivalence rules."""

import pytest

from trustmerge_api.agreement import is_missing, values_agree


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
