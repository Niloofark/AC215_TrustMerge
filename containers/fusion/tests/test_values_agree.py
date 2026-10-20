import pytest

from fusion_engine.scoring import values_agree


def test_same_fact_rules():
    assert values_agree("name", "Volkswagen group", "Volkswagen Group")          # same words
    assert not values_agree("name", "Volkswagen", "Volkswagen Group")
    assert values_agree("assets", "446900000000", "450000000000")                # within 2%
    assert not values_agree("assets", "323400000000", "446900000000")
    assert values_agree("founded", "1937-05-28", "1937-01-01")                   # same year
    assert not values_agree("industry", "Major Banks", "Banks")                  # identical only
    assert not values_agree("city", "", "Wolfsburg")


def test_keypeople_agree_only_on_the_same_names():
    fused = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]'
    assert values_agree("keypeople", '["Candace Bradshaw", "samuel smith (watchmaker)"]', fused)  # order, case
    assert not values_agree("keypeople", '["Samuel Smith (watchmaker)"]', fused)  # part of a combined list
    assert not values_agree("keypeople", '["Someone Else"]', fused)


def test_union_of_different_lists_is_not_supported():
    # Manpower: DBpedia and FullContact name different people; the union must not look confident
    from fusion_engine.baseline import RuleChoice, fuse_one
    from fusion_engine.rules import Candidate
    cands = [Candidate('["Elmer Winter"]', "dbpedia"), Candidate('["Vidya Gowda"]', "fullcontact")]
    d = fuse_one("r", "c", "keypeople", cands, RuleChoice("union"))
    assert d.supporting_sources == []
    assert d.confidence == 0.25


# Cases where the app (containers/api, agreement.py) says "same names"; fusion must say the same
@pytest.mark.parametrize("a, b, same", [
    ('["J. Smith"]', '["J Smith"]', True),                      # punctuation
    ('["John Smith"]', '["Smith John"]', True),                 # word order
    ('["Smith, John"]', '["John", "Smith"]', True),             # the app splits on commas
    ('["José Ángel"]', '["jose angel"]', True),                  # accents and case
    ('["Ann Lee", "Bo Chen"]', '["Bo Chen"]', False),           # part of a list
    ('["Ann Lee"]', '["Ann Leer"]', False),
])
def test_keypeople_names_are_cleaned_like_the_app(a, b, same):
    assert values_agree("keypeople", a, b) is same


def test_accents_and_case_do_not_matter_for_names_and_places():
    # the app folds accents too (Credit Agricole case from the MS2 run)
    assert values_agree("name", "Credit Agricole", "Crédit Agricole")
    assert values_agree("city", "Zürich", "zurich")
    assert not values_agree("name", "Credit Agricole", "Credit Suisse")


def test_reason_for_the_same_name_written_differently():
    from fusion_engine.baseline import RuleChoice, fuse_one
    from fusion_engine.rules import Candidate
    cands = [Candidate("Credit Agricole", "forbes"), Candidate("Crédit Agricole", "fullcontact")]
    d = fuse_one("r", "c", "name", cands, RuleChoice("voting"))
    assert d.confidence == 0.75
    assert d.reason == "All 2 sources agree (written slightly differently). Confidence 0.75."


def test_reasons_name_the_right_cause():
    from fusion_engine.decision import CandidateView, explain
    one = [CandidateView(value="Acme", sources=["dbpedia", "forbes"], record_ids=["d1", "f1"])]
    # one source does not count, but not because of a vague label
    assert explain(one, "Acme", 0.5, agreeing=1, total_sources=2, weak_sources=0).startswith(
        "All 2 sources give this value, but 1 of them does not count as support.")
    two = [CandidateView(value="100", sources=["forbes"], record_ids=["f1"]),
           CandidateView(value="101.5", sources=["dbpedia"], record_ids=["d1"])]
    assert explain(two, "100", 0.75, agreeing=2, total_sources=2, attribute="assets") == \
        "All 2 sources agree (within tolerance). Confidence 0.75."


def test_two_values_without_words_agree_as_in_the_app():
    # the app's _same_words compares word sets, so two punctuation-only values agree
    assert values_agree("name", "—", "...")
    assert values_agree("city", "!!", "?")
    assert not values_agree("name", "—", "Acme")
