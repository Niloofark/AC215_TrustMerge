"""Tests for the column-mapping suggester used by the upload screen."""

from conftest import SCHEMA
from trustmerge_api.schema import load_target_schema, score_column, suggest_mapping

ATTRS = load_target_schema(SCHEMA)


def test_real_source_headers_map_to_target_attributes():
    # Headers of the three MaDI-Bench sources plus camelCase variants
    columns = ["companyName", "foundingYear", "hq_city", "keyPeople", "revenue", "id"]
    mapping = {c: attr for c, (attr, _) in suggest_mapping(columns, ATTRS).items()}
    assert mapping == {
        "companyName": "name",
        "foundingYear": "founded",
        "hq_city": "city",
        "keyPeople": "keypeople",
        "revenue": "revenue",
        "id": None,
    }


def test_each_attribute_used_once_best_column_wins():
    mapping = suggest_mapping(["revenue", "sales"], ATTRS)
    assert mapping["revenue"] == ("revenue", 1.0)
    assert mapping["sales"][0] is None  # revenue already taken by the exact match


def test_scores():
    name = next(a for a in ATTRS if a.name == "name")
    assert score_column("Company Name", name) == 1.0
    assert score_column("", name) == 0.0
    assert score_column("zzz", name) < 0.6
