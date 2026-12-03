import json

from fusion_engine.rules import Candidate, apply_rule, to_list

P = ["forbes", "dbpedia", "fullcontact"]


def c(value, source):
    return Candidate(value=value, source=source)


def test_voting_majority_and_tie_break():
    cands = [c("Germany", "dbpedia"), c("germany ", "fullcontact"), c("Austria", "forbes")]
    assert apply_rule("voting", cands, P)[0] == "Germany"
    tie = [c("A", "dbpedia"), c("B", "forbes")]
    assert apply_rule("voting", tie, P)[0] == "B"  # forbes has priority


def test_favour_sources_skips_missing():
    cands = [c("", "forbes"), c("1937-01-01", "dbpedia")]
    assert apply_rule("favour_sources", cands, P) == ("1937-01-01", ["dbpedia"])


def test_numeric_rules():
    cands = [c("446900000000", "forbes"), c("323400000000", "dbpedia")]
    assert apply_rule("maximum", cands, P)[0] == "446900000000"
    assert apply_rule("median", cands, P)[0] == "385150000000"


def test_dates():
    cands = [c("1937-01-01", "dbpedia"), c("1938-05-01", "fullcontact")]
    assert apply_rule("earliest", cands, P)[0] == "1937-01-01"


def test_union_outputs_json_list():
    lists = [c('["Ann", "Bob"]', "dbpedia"), c("bob; Cy", "fullcontact")]
    value, sources = apply_rule("union", lists, P)
    assert json.loads(value) == ["Ann", "Bob", "Cy"] and sources == ["dbpedia", "fullcontact"]


def test_to_list_keeps_commas_inside_names():
    assert to_list("Smith, John; Doe, Jane") == ["Smith, John", "Doe, Jane"]


def test_no_candidates_is_unresolved():
    assert apply_rule("voting", [], P) == (None, [])
