"""Steps 1 to 3: attribute types, the cleaned columns Splink compares, loading sources, and what each pair compares."""

import json
from pathlib import Path

import pandas as pd
import pytest

import cli

# What step 1 makes of the Companies schema (README, Steps)
COMPANY_KINDS = {
    "name": "text",
    "founded": "date",
    "country": "category",
    "city": "text",
    "industry": "category",
    "assets": "number",
    "revenue": "number",
    "keypeople": "list",
}


def test_the_companies_schema_gives_each_attribute_its_type(schema: Path) -> None:
    assert cli.load_attribute_kinds(schema) == COMPANY_KINDS


def test_each_json_schema_type_maps_to_a_kind(tmp_path: Path) -> None:
    path = tmp_path / "target_schema.json"
    path.write_text(
        json.dumps(
            {
                "properties": {
                    "id": {"type": "string"},
                    "tags": {"type": "array"},
                    "employees": {"type": "integer"},
                    "price": {"type": "number"},
                    "opened": {"type": "string", "format": "date"},
                    "sector": {"type": "string", "x-pydi-taxonomy": "sectors.csv"},
                    "size": {"type": "string", "enum": ["small", "large"]},
                    "nation": {"type": "string", "format": "country-name"},
                    "motto": {"type": "string"},
                }
            }
        )
    )
    # id is the identifier, not an attribute to compare
    assert cli.load_attribute_kinds(path) == {
        "tags": "list",
        "employees": "number",
        "price": "number",
        "opened": "date",
        "sector": "category",
        "size": "category",
        "nation": "category",
        "motto": "text",
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Gannett Co.", ["gannett", "co"]),
        ("A. B. Smith_Jones", ["smith", "jones"]),  # one-letter words dropped, "_" splits words
        ("Crédit Agricole", ["crédit", "agricole"]),  # accents kept
        ("...", []),
    ],
)
def test_words_are_lowercase_and_at_least_two_letters(value: str, expected: list[str]) -> None:
    assert cli.words(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('["Tim Cook", "Jeff Williams"]', ["tim cook", "jeff williams"]),
        ('["Tim Cook", " ", ""]', ["tim cook"]),
        ("[]", None),
        ('["", " "]', None),
        ("Tim Cook", None),  # not JSON
        ('"Tim Cook"', None),  # JSON, but not a list
        (None, None),
    ],
)
def test_keypeople_lists_are_parsed_and_lowercased(value: str | None, expected: list[str] | None) -> None:
    assert cli.parse_list(value) == expected


def test_prepare_cleans_each_kind_and_keeps_ids_as_text() -> None:
    df = pd.DataFrame(
        {
            "record_id": ["007", "x2"],
            "source": ["forbes", "forbes"],
            "name": ["Gannett Co.", " "],
            "country": [" United States ", ""],
            "founded": ["1923-05-01", "unknown"],
            "assets": ["1.5e9", "n/a"],
            "keypeople": ['["Gracia Martore"]', ""],
            "website": ["gannett.com", ""],
        }
    )
    out = cli.prepare(df, COMPANY_KINDS)
    # website is not in the schema, so it is not compared
    assert set(out.columns) == {
        "unique_id",
        "source",
        "name",
        "name_words",
        "country",
        "founded",
        "assets",
        "keypeople",
    }
    assert out["unique_id"].tolist() == ["007", "x2"]
    filled, blank = out.iloc[0], out.iloc[1]
    assert filled["name"] == "gannett co"
    assert filled["name_words"] == ["gannett", "co"]
    assert filled["country"] == "united states"
    assert filled["founded"] == 1923
    assert filled["assets"] == 1.5e9
    assert filled["keypeople"] == ["gracia martore"]
    # Blanks and values that don't parse become missing, which Splink treats as unknown rather than a mismatch
    assert blank[["name", "name_words", "country", "founded", "assets", "keypeople"]].isna().all()


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    pd.DataFrame(rows).to_csv(path, index=False)


def test_each_csv_is_a_source_named_after_its_file(tmp_path: Path) -> None:
    _write(tmp_path / "forbes.csv", [{"record_id": "007", "source": "Forbes 2000", "name": "Gannett"}])
    _write(
        tmp_path / "dbpedia.csv",
        [
            {
                "record_id": "http://dbpedia.org/resource/Gannett",
                "source": "dbpedia",
                "name": "Gannett Company",
            }
        ],
    )
    # Not sources: schema_mapping.csv by name, even with the right columns, and a CSV without them
    _write(tmp_path / "schema_mapping.csv", [{"record_id": "m1", "source": "mapping", "name": "x"}])
    _write(tmp_path / "notes.csv", [{"text": "no record_id or source"}])
    raw, prepared = cli.load_sources(tmp_path, COMPANY_KINDS)
    assert sorted(raw) == sorted(prepared) == ["dbpedia", "forbes"]
    assert raw["forbes"]["record_id"].tolist() == ["007"]  # read as text, so the leading zeros stay
    assert prepared["forbes"]["source"].tolist() == ["forbes"]  # the file's name, not the column's value


def test_fewer_than_two_sources_is_an_error(tmp_path: Path) -> None:
    _write(tmp_path / "forbes.csv", [{"record_id": "f1", "source": "forbes", "name": "Gannett"}])
    with pytest.raises(ValueError, match="need at least two sources"):
        cli.load_sources(tmp_path, COMPANY_KINDS)


def test_a_repeated_record_id_stops_the_run(tmp_path: Path) -> None:
    _write(
        tmp_path / "forbes.csv",
        [
            {"record_id": "f1", "source": "forbes", "name": "Gannett"},
            {"record_id": "f1", "source": "forbes", "name": "Exelon"},
        ],
    )
    _write(tmp_path / "dbpedia.csv", [{"record_id": "d1", "source": "dbpedia", "name": "Gannett"}])
    # An assert today; a ValueError would do as well
    with pytest.raises((AssertionError, ValueError), match=r"forbes\.csv: record_id is not unique"):
        cli.load_sources(tmp_path, COMPANY_KINDS)


def _levels(kind: str) -> list[dict[str, str]]:
    return cli.comparison("x", kind).get_comparison("duckdb").as_dict()["comparison_levels"]


@pytest.mark.parametrize(
    ("kind", "labels"),
    [
        (
            "text",
            [
                "Exact match on x",
                "word Jaccard >= 0.6",
                "Jaro-Winkler distance of x >= 0.88",
                "any shared word",
            ],
        ),
        ("category", ["Exact match on x"]),
        ("date", ["Exact match on x", "Absolute difference of 'x' <= 2"]),
        ("number", [f"Percentage difference of 'x' within {p}%" for p in ("1.00", "5.00", "10.00")]),
        ("list", ["Array intersection size >= 1"]),
    ],
)
def test_each_kind_has_the_similarity_levels_the_readme_lists(kind: str, labels: list[str]) -> None:
    # Most similar first, between "missing" (no evidence either way) and "else" (evidence against)
    assert [level["label_for_charts"] for level in _levels(kind)] == [
        "x is NULL",
        *labels,
        "All other comparisons",
    ]


def test_word_overlap_levels_use_the_documented_thresholds() -> None:
    # Their labels are written by hand, so check the conditions themselves: shared words / all distinct words
    jaccard = 'len(list_intersect("x_words_l", "x_words_r")) / len(list_distinct(list_concat("x_words_l", "x_words_r")))'
    conditions = [level["sql_condition"] for level in _levels("text")]
    assert conditions[2] == f"{jaccard} >= 0.6"
    assert conditions[4] == f"{jaccard} > 0"


def test_a_pair_compares_only_the_columns_both_sources_fill_in() -> None:
    kinds = {
        "name": "text",
        "country": "category",
        "industry": "category",
        "assets": "number",
        "city": "text",
    }
    left = pd.DataFrame(
        {
            "name": ["a", "b", "c", "d"],
            "country": ["x", "y", "x", "y"],
            "industry": ["i", "j", None, None],
            "assets": [None] * 4,
        }
    )
    right = pd.DataFrame(
        {
            "name": ["a", "b", "c", "d"],
            "country": ["x", None, None, None],
            "industry": ["i", "j", "i", "j"],
            "assets": [1.0] * 4,
            "city": ["p", "q", "r", "s"],
        }
    )
    settings = cli.build_pair_settings(left, right, kinds)
    # assets is empty on the left and city exists only on the right
    assert settings["shared"] == ["name", "country", "industry"]
    assert len(settings["comparisons"]) == 3
    assert settings["block_col"] == "name"
    # Training blocks on the category that is filled in most on both sides:
    # country covers 1 of 4 right records, industry 2 of 4 left ones
    assert settings["train_col"] == "industry"


def test_without_a_shared_category_there_is_no_second_training_block() -> None:
    both = pd.DataFrame({"name": ["a"], "assets": [1.0]})
    assert cli.build_pair_settings(both, both, {"name": "text", "assets": "number"})["train_col"] is None


def test_a_pair_needs_names_on_both_sides() -> None:
    left = pd.DataFrame({"name": [None, None], "country": ["x", "y"]})
    right = pd.DataFrame({"name": ["a", "b"], "country": ["x", "y"]})
    with pytest.raises(ValueError, match="'name'"):
        cli.build_pair_settings(left, right, {"name": "text", "country": "category"})


def test_candidates_are_the_pairs_whose_names_share_a_word() -> None:
    left = cli.prepare(
        pd.DataFrame(
            {
                "record_id": ["l1", "l2", "l3"],
                "source": "a",
                "name": ["Toyota Motor", "Gannett Co.", "Exelon"],
            }
        ),
        {"name": "text"},
    )
    right = cli.prepare(
        pd.DataFrame(
            {"record_id": ["r1", "r2"], "source": "b", "name": ["Toyota Industries Motor", "Gannett"]}
        ),
        {"name": "text"},
    )
    # Two shared words still give one pair; Exelon shares nothing
    assert cli.candidate_pairs(left, right).values.tolist() == [["l1", "r1"], ["l2", "r2"]]


def test_the_category_mismatch_rate_comes_from_identical_names() -> None:
    names = [f"company {i}" for i in range(40)]
    left = pd.DataFrame({"name": names, "country": ["x"] * 40})
    # 4 of the 40 identical-name pairs disagree on country
    right = pd.DataFrame({"name": names, "country": ["y"] * 4 + ["x"] * 36})
    assert cli.same_name_mismatch_rate(left, right, "country") == pytest.approx(0.1)
    # Too few identical names to measure: EM learns it instead
    assert cli.same_name_mismatch_rate(left[:10], right[:10], "country") is None
    # Never 0 or 1, so neither level becomes proof on its own
    assert cli.same_name_mismatch_rate(left, left, "country") == 0.01


def test_a_measured_mismatch_rate_is_fixed_in_the_category_levels() -> None:
    levels = cli.comparison("x", "category", mismatch_rate=0.1).get_comparison("duckdb").as_dict()
    fixed = {
        level["label_for_charts"]: (level.get("m_probability"), level.get("fix_m_probability"))
        for level in levels["comparison_levels"]
    }
    assert fixed["Exact match on x"] == (pytest.approx(0.9), True)
    assert fixed["All other comparisons"] == (pytest.approx(0.1), True)


def test_pair_settings_measure_each_category_from_identical_names() -> None:
    names = [f"company {i}" for i in range(40)]
    left = pd.DataFrame({"name": names, "country": ["x"] * 40})
    right = pd.DataFrame({"name": names, "country": ["y"] * 8 + ["x"] * 32})
    settings = cli.build_pair_settings(left, right, {"name": "text", "country": "category"})
    assert settings["category_mismatch_rates"] == {"country": pytest.approx(0.2)}


@pytest.mark.parametrize(
    ("pairs", "untrained", "error", "minimum", "verdict"),
    [
        ([312, 7750], 0, None, 100, None),
        ([150, None], 0, None, 100, None),  # no shared category: one training pass
        ([3, 40], 0, None, 100, "training pass 1 saw 3 pairs (fewer than 100)"),
        ([150, 40], 0, None, 100, "training pass 2 saw 40 pairs (fewer than 100)"),
        ([150, 150], 2, None, 100, "2 comparison levels untrained"),
        (
            None,
            None,
            "EMTrainingException: no record pairs",
            100,
            "Splink stopped: EMTrainingException: no record pairs",
        ),
        ([3, 40], 2, None, 0, None),  # 0: the size checks are off, as for the 12-company test sources
        (None, None, "boom", 0, "Splink stopped: boom"),
    ],
)
def test_training_verdict(pairs, untrained, error, minimum, verdict) -> None:
    assert cli.training_verdict(pairs, untrained, error, minimum) == verdict


def test_untrained_levels_are_levels_without_m_or_u() -> None:
    model = {
        "comparisons": [
            {
                "comparison_levels": [
                    {"is_null_level": True},
                    {"m_probability": 0.9, "u_probability": 0.1},
                    {"u_probability": 0.2},
                    {"m_probability": 0.1},
                ]
            }
        ]
    }
    assert cli.untrained_levels(model) == 2
