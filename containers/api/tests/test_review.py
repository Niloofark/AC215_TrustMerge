"""Tests for review: three-way status, final state after decisions, options, evidence."""

import pytest

from trustmerge_api.review import (
    AUTO_ACCEPTED,
    NEEDS_REVIEW,
    REVIEWER_ACCEPTED,
    REVIEWER_EDITED,
    REVIEWER_UNRESOLVED,
    UNRESOLVED,
    auto_status,
    evidence_for,
    final_state,
    is_current,
    options_for,
    value_confidence,
)
from trustmerge_api.runs import Candidate, build_cell


def _cell(attribute, fused, values):
    cands = [Candidate(f"r{i}", src, v) for i, (src, v) in enumerate(values)]
    return build_cell("k", "c", attribute, fused, cands)


class TestStatus:
    def test_threshold_is_inclusive(self):
        cell = _cell("name", "Acme", [("forbes", "Acme"), ("dbpedia", "Acme")])  # 0.75
        assert auto_status(cell, 0.75) == AUTO_ACCEPTED
        assert auto_status(cell, 0.76) == NEEDS_REVIEW

    def test_no_values_is_unresolved(self):
        assert auto_status(_cell("name", "", []), 0.0) == UNRESOLVED

    def test_final_state_without_decision(self):
        review = _cell("revenue", "5", [("forbes", "5"), ("dbpedia", "9")])  # 0.5
        assert final_state(review, 0.75, None) == (NEEDS_REVIEW, "5")
        assert final_state(_cell("name", "", []), 0.75, None) == (UNRESOLVED, "")

    def test_final_state_with_decisions(self):
        cell = _cell("revenue", "5", [("forbes", "5"), ("dbpedia", "9")])
        assert final_state(cell, 0.75, {"action": "edit", "value": "7"}) == (REVIEWER_EDITED, "7")
        assert final_state(cell, 0.75, {"action": "unresolved", "value": None}) == (
            REVIEWER_UNRESOLVED,
            "",
        )


class TestOptions:
    def test_groups_equivalent_values_and_marks_selected_first(self):
        cell = _cell(
            "founded",
            "1925-01-01",
            [("forbes", "1921-01-01"), ("dbpedia", "1921-06-01"), ("fullcontact", "1925-01-01")],
        )
        opts = options_for(cell)
        assert [(o.value, o.sources, o.support, o.is_selected) for o in opts] == [
            ("1925-01-01", ["fullcontact"], 1, True),
            ("1921-01-01", ["dbpedia", "forbes"], 2, False),
        ]
        assert [o.share for o in opts] == [
            pytest.approx(1 / 3, abs=1e-4),
            pytest.approx(2 / 3, abs=1e-4),
        ]

    def test_selected_option_carries_the_fused_text(self):
        # 1921-05-01 agrees with the fused 1921-01-01 (same year), but accepting must keep the fused text
        opts = options_for(_cell("founded", "1921-01-01", [("dbpedia", "1921-05-01")]))
        assert [(o.value, o.is_selected) for o in opts] == [("1921-01-01", True)]

    def test_fused_value_found_in_no_source_is_added(self):
        opts = options_for(_cell("assets", "300", [("forbes", "100"), ("dbpedia", "200")]))
        assert opts[0].value == "300" and opts[0].is_selected and opts[0].support == 0
        assert len(opts) == 3

    def test_an_aggregate_credits_no_source(self):
        # 103.5 is within 2 % of 101.9 but not of its group's 100; only key-people lists are
        # credited on the added option, so it still lists no source.
        opts = options_for(_cell("assets", "103.5", [("forbes", "100"), ("dbpedia", "101.9")]))
        assert [(o.value, o.sources) for o in opts if o.is_selected] == [("103.5", [])]


class TestCombinedKeyPeople:
    """Fusion combines the founders the sources list (Smiths Group in the validation gold)."""

    SMITH = '["Samuel Smith (watchmaker)"]'
    BRADSHAW = '["Candace Bradshaw"]'
    COMBINED = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]'

    def _combined(self):
        return _cell("keypeople", self.COMBINED, [("dbpedia", self.SMITH), ("fullcontact", self.BRADSHAW)])

    def test_confidence_still_needs_the_same_list(self):
        # A combined list is backed by every source by construction, so agreement would say
        # nothing about a wrong match; confidence keeps exact matching: (0 + 1) / (2 + 2).
        cell = self._combined()
        assert (cell.support, cell.n_sources, cell.confidence) == (0, 2, 0.25)

    def test_combined_option_lists_the_sources_it_combines(self):
        opts = options_for(self._combined())
        assert [(o.value, o.sources, o.record_ids, o.support, o.is_selected) for o in opts] == [
            # credited, not given whole: support 0 with sources marks a combined list
            (self.COMBINED, ["dbpedia", "fullcontact"], ["r0", "r1"], 0, True),
            (self.SMITH, ["dbpedia"], ["r0"], 1, False),
            (self.BRADSHAW, ["fullcontact"], ["r1"], 1, False),
        ]

    def test_evidence_says_the_list_combines_the_sources(self):
        cell = self._combined()
        assert evidence_for(cell, options_for(cell)) == (
            "0 of 2 sources agree with the selected value. "
            "No single source gives this list; it combines the names of 2 sources. "
            "Sources give 2 different values."
        )

    def test_a_list_with_a_name_from_no_source_is_not_credited(self):
        cell = _cell("keypeople", '["Samuel Smith (watchmaker)", "Bogus Person"]', [("dbpedia", self.SMITH)])
        assert options_for(cell)[0].sources == []
        assert "does not appear in any source" in evidence_for(cell, options_for(cell))


class TestEvidence:
    def test_numeric_spread(self):
        cell = _cell("revenue", "100", [("forbes", "100"), ("dbpedia", "80")])
        # spread = (100 - 80) / 100 = 20 %
        assert evidence_for(cell, options_for(cell)) == (
            "1 of 2 sources agree with the selected value. Source values differ by up to 20%."
        )

    def test_year_gap(self):
        cell = _cell("founded", "1921", [("forbes", "1921"), ("fullcontact", "1925")])
        assert "differ by 4 years" in evidence_for(cell, options_for(cell))

    def test_single_source_and_missing(self):
        single = _cell("city", "Boston", [("dbpedia", "Boston")])
        assert evidence_for(single, options_for(single)) == (
            "The only source agrees with the selected value. "
            "Only one source provides this value, so it cannot be cross-checked."
        )
        other = _cell("city", "Boston", [("dbpedia", "Cambridge")])
        assert evidence_for(other, options_for(other)).startswith(
            "The only source gives a different value. The selected value does not appear in any source."
        )
        two = _cell("city", "", [("dbpedia", "Boston"), ("forbes", "Boston")])
        assert (
            evidence_for(two, options_for(two))
            == "2 sources provide a value, but the fusion step selected none."
        )
        empty = _cell("city", "", [])
        assert evidence_for(empty, []) == "No source provides a value for this attribute."
        unchosen = _cell("city", "", [("dbpedia", "Boston")])
        assert "selected none" in evidence_for(unchosen, options_for(unchosen))


class TestDecisionHelpers:
    def test_stale_decision_is_not_current(self):
        cell = _cell("revenue", "5", [("forbes", "5")])
        assert is_current(cell, {"previous_value": "5"}) is True
        assert is_current(cell, {"previous_value": "4"}) is False
        assert is_current(_cell("revenue", "", []), {"previous_value": None}) is True

    def test_value_confidence(self):
        cell = _cell("revenue", "500", [("forbes", "500"), ("dbpedia", "600")])  # 0.5
        assert value_confidence(cell, AUTO_ACCEPTED, "500") == 0.5
        assert value_confidence(cell, REVIEWER_ACCEPTED, "500") == 0.5
        assert value_confidence(cell, REVIEWER_ACCEPTED, "600") is None
        assert value_confidence(cell, REVIEWER_UNRESOLVED, "") is None
