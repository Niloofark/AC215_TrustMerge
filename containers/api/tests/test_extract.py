import json
from time import perf_counter

import pytest

from trustmerge_api.extract.numbers import plain_number
from trustmerge_api.extract.service import Limiter, ModelReply, read_company

TEXT = "Air Canada is Canada's largest airline. Revenue was US$16.1 billion. Michael Rousseau is president."


def reply(items):
    return ModelReply(raw_json=json.dumps({"items": items}), model="fake")


def test_read_company_keeps_only_evidenced_values():
    result = read_company(
        TEXT,
        reply(
            [
                {"field": "name", "value": "Air Canada", "quote": "Air Canada is Canada's largest airline"},
                {"field": "revenue", "value": "US$16.1 billion", "quote": "Revenue was US$16.1 billion"},
                {"field": "country", "value": "Canada", "quote": "missing"},
                {"field": "id", "value": "bad", "quote": "bad"},
            ]
        ),
    )
    assert [field.field for field in result.fields] == ["name", "revenue"]
    assert result.fields[1].number == "16100000000"
    assert result.dropped[0].reason == "quote_not_found"
    assert result.suggested_id.startswith("web-")


def test_model_text_is_literal_and_keypeople_needs_whole_names():
    result = read_company(
        "Ratio (a+)+$ 5. Also met A.B. Smith.",
        reply(
            [
                {"field": "industry", "value": "(a+)+$ 5", "quote": "(a+)+$ 5"},
                {"field": "keypeople", "value": "Al", "quote": "A.B. Smith"},
            ]
        ),
    )
    assert result.fields[0].quote == "(a+)+$ 5"
    assert result.dropped[0].reason == "name_not_in_text"


def test_plain_number_only_accepts_stated_usd_amounts():
    assert plain_number("$2.1 billion") == "2100000000"
    assert plain_number("US$ 450 million") == "450000000"
    assert plain_number("1,234,567") == "1234567"
    assert plain_number("€3 billion") is None
    assert plain_number("about $2 billion") is None
    assert plain_number("999 trillion dollars") is None
    precise = "123456789012345678901234567890.123"
    assert plain_number(precise + " USD") == precise


@pytest.mark.parametrize(
    ("text", "quote", "value", "expected"),
    [
        ("Revenue was €5 billion.", "5 billion", "5 billion", None),
        ("Revenue was CAD 5 billion.", "CAD 5 billion", "5 billion", None),
        ("Revenue was 5 billion AUD.", "5 billion", "5 billion", None),
        ("Revenue was A$5 billion.", "A$5 billion", "$5 billion", None),
        ("Revenue was HK$5 billion.", "$5 billion", "$5 billion", None),
        ("Revenue was R$5 billion.", "$5 billion", "$5 billion", None),
        ("Revenue was NT$5 billion.", "$5 billion", "$5 billion", None),
        ("Revenue was 5 billion euros.", "5 billion", "5 billion", None),
        ("Revenue was 5 billion Canadian dollars.", "5 billion", "5 billion", None),
        ("Revenue was SEK 5 billion.", "5 billion", "5 billion", None),
        ("Revenue was RMB 5 billion.", "5 billion", "5 billion", None),
        ("Revenue was ₫5 billion.", "5 billion", "5 billion", None),
        ("Revenue was Rs. 5 billion.", "Rs. 5 billion", "5 billion", None),
        ("Revenue was Rs." + " " * 30 + "5 billion.", "5 billion", "5 billion", None),
        ("Revenue was RM5 billion.", "RM5 billion", "5 billion", None),
        ("Revenue was 5 billion rand.", "5 billion", "5 billion", None),
        ("Revenue was 5 billion in Canadian dollars.", "5 billion", "5 billion", None),
        ("Revenue in euros was 5 billion.", "5 billion", "5 billion", None),
        ("Revenue (€): 5 billion.", "5 billion", "5 billion", None),
        ("Figures in Japanese yen. Revenue was 5 billion.", "5 billion", "5 billion", None),
        ("Figures in euros.\nRevenue was 5 billion.", "5 billion", "5 billion", None),
        ("Figures in euros.\n\nRevenue was 5 billion.", "5 billion", "5 billion", None),
        ("Figures in euros. Acme grew. Revenue was 5 billion.", "5 billion", "5 billion", None),
        ("Figures in euros. In 2023, Acme grew. Revenue was 5 billion.", "5 billion", "5 billion", None),
        ("In euros. Revenue was 5 billion.", "5 billion", "5 billion", None),
        ("Revenue (in millions): $5,000", "$5,000", "$5,000", None),
        ("Figures in millions. Revenue: 5,000.", "5,000", "5,000", None),
        ("(in millions of euros) Revenue: 5,000", "5,000", "5,000", None),
        ("Revenue ($m): 5,000", "5,000", "5,000", None),
        ("Revenue (US$ million): 5,000", "5,000", "5,000", None),
        ("Revenue (millions): 5,000", "5,000", "5,000", None),
        ("Revenue (US$'000): 5,000", "5,000", "5,000", None),
        ("Revenue (in USD bn): 5.2", "5.2", "5.2", None),
        ("($ in millions)\nRevenue: 5,000", "5,000", "5,000", None),
        ("(Dollars in millions)\nRevenue: 5,000", "5,000", "5,000", None),
        ("Dollars in millions\nRevenue: 5,000", "5,000", "5,000", None),
        ("Amounts are presented in euros.\nRevenue was 5 billion.", "5 billion", "5 billion", None),
        ("Revenue was 5 billion. Figures in euros.", "5 billion", "5 billion", None),
        ("Euro area. Revenue was 5 billion.", "5 billion", "5 billion", "5000000000"),
        ("Revenue in NYC was 5 billion.", "5 billion", "5 billion", "5000000000"),
        ("Revenue was 5 billion dollars.", "5 billion", "5 billion", "5000000000"),
        ("Revenue was 5 billion US dollars.", "5 billion", "5 billion", "5000000000"),
        ("Revenue was 5 billion in 2023.", "5 billion", "5 billion", "5000000000"),
        ("Revenue was $5m.", "$5m", "$5m", "5000000"),
        ("Revenue: $5 billion; R&D $k", "$5 billion", "$5 billion", None),
        ("Acme had $5 billion in sales.", "$5 billion", "$5 billion", "5000000000"),
        ("Revenue\tUS$5 billion (2023)\nTotal assets", "US$5 billion", "US$5 billion", "5000000000"),
        ("Revenue\tUS$5 billion\nTotal assets", "US$5 billion", "US$5 billion", "5000000000"),
        ("Revenue was $5 billion and assets were $9 billion.", "$5 billion", "$5 billion", "5000000000"),
        (
            "Air Canada (TSX: AC) reported revenue of US$16.1 billion for 2023.",
            "US$16.1 billion",
            "US$16.1 billion",
            "16100000000",
        ),
        ("Revenue was $5 billion. It operates in USA and Canada.", "$5 billion", "$5 billion", "5000000000"),
        ("Revenue was $5 billion. Employees join a 401(k) plan.", "$5 billion", "$5 billion", "5000000000"),
        ("Revenue was $5 billion. (ALL RIGHTS RESERVED)", "$5 billion", "$5 billion", "5000000000"),
        (
            "In 2019, Air Canada bought a stake for €500 million.\n"
            "In May the company won a contract in EUR.\n"
            "* In 2019, sales hit €5m.\n"
            "\u2022 In EUR terms, sales grew.\n"
            "(m) Management team\n"
            "(k) Other\n" + "Report section line.\n" * 200 + "Revenue was US$16.1 billion.",
            "US$16.1 billion",
            "US$16.1 billion",
            "16100000000",
        ),
        (
            "Revenue was $5 billion. Michael Rousseau (CEO) leads it.",
            "$5 billion",
            "$5 billion",
            "5000000000",
        ),
        (
            "Revenue was $5 billion. It serves tens of millions of passengers.",
            "$5 billion",
            "$5 billion",
            "5000000000",
        ),
        (
            "(Dollars in millions)\n" + "Report section line.\n" * 20 + "Revenue: 5,000",
            "5,000",
            "5,000",
            None,
        ),
        ("Revenue was US$5 billion.", "US$5 billion", "US$5 billion", "5000000000"),
        ("Revenue was US$5 billion.", "$5 billion", "$5 billion", "5000000000"),
        ("Revenue was 5\n billion.", "5 billion", "5 billion", "5000000000"),
        ("Revenue was 15 billion.", "5 billion", "5 billion", None),
        ("Revenue was $2.5 billion.", "5 billion", "5 billion", None),
        ("Revenue was $5 billion.", "$5", "$5", None),
    ],
)
def test_money_number_needs_supported_usd_or_unmarked_amount(text, quote, value, expected):
    result = read_company(text, reply([{"field": "revenue", "value": value, "quote": quote}]))
    assert result.fields[0].number == expected


@pytest.mark.parametrize(
    "heading",
    [
        "(€)",
        "(£)",
        "(in €)",
        "(Amounts in €)",
        "Figures in €",
        "Amounts in ¥ millions",
        "(1)\tIn thousands",
        "(a) In millions",
        "€ in millions",
        "C$ in millions",
        "(m)",
        "(k)",
        "(bn)",
        "(mn)",
        "$m",
        "USD m",
        "$ millions",
        "$000",
        "£m",
        "€m",
        "EUR m",
        "USDm",
        "C$m",
        "(m) FY 2023",
        "(1) $ in millions",
        "(a) € in millions",
        "(1) (€)",
        "(1) ($ in millions)",
        "(1) (Dollars in millions)",
        "(a) (in millions)",
        "(a) £m",
        "(2) $000",
        "Note: $m",
        "(iii) in millions",
        "(in crores)",
    ],
)
def test_distant_report_heading_clears_number(heading):
    text = heading + "\n" + "Report section line.\n" * 200 + "Revenue: 5,000"
    result = read_company(text, reply([{"field": "revenue", "value": "5,000", "quote": "Revenue: 5,000"}]))
    assert result.fields[0].number is None


def test_limiter_window_expires_with_fake_clock():
    now = [0.0]
    limiter = Limiter(1, clock=lambda: now[0])
    assert limiter.acquire() is None
    limiter.slots.release()
    assert limiter.acquire() == 60
    now[0] = 61.0
    assert limiter.acquire() is None


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ({"field": "api_key", "value": "x", "quote": "x"}, None),
        ({"field": "name", "value": 3, "quote": "x"}, "invalid"),
        ({"field": "name", "value": "Acme", "quote": []}, "invalid"),
        ({"field": "name", "value": None, "quote": "x"}, "invalid"),
        ({"field": "name", "value": "x" * 501, "quote": "x"}, "too_long"),
        ({"field": "name", "value": "Acme", "quote": "x" * 301}, "too_long"),
        ({"field": "name", "value": "   ", "quote": "x"}, "empty"),
    ],
)
def test_read_company_salvages_bad_items(item, reason):
    result = read_company("Acme", reply([item]))
    assert result.fields == []
    assert (result.dropped[0].reason if result.dropped else None) == reason


def test_first_32_duplicate_offsets_and_whitespace_slice():
    text = "Acme\n\nCorporation"
    items = [{"field": "name", "value": "Acme Corporation", "quote": "Acme Corporation"}]
    items += [{"field": "name", "value": "Acme", "quote": "Acme"}]
    items += [{"field": "country", "value": "No", "quote": "No"}] * 38
    result = read_company(text, reply(items))
    assert result.fields[0].quote == text and (result.fields[0].start, result.fields[0].end) == (0, len(text))
    assert len(result.dropped) == 31 and result.dropped[0].reason == "duplicate"
    assert result.suggested_id == read_company(text, reply([])).suggested_id


def test_loose_quote_expansion_still_has_a_length_limit():
    text = "Acme" + " " * 286 + "Corporation"
    assert len(text) == 301
    result = read_company(text, reply([{"field": "name", "value": "Acme", "quote": "Acme Corporation"}]))
    assert result.fields == []
    assert result.dropped[0].reason == "too_long"


@pytest.mark.parametrize("quote", [".*", "(a+)+$", "[", "("])
def test_loose_quote_treats_model_punctuation_as_literal(quote):
    start = perf_counter()
    result = read_company("a" * 19_999 + "!", reply([{"field": "name", "value": "Acme", "quote": quote}]))
    assert perf_counter() - start < 1
    assert result.dropped[0].reason == "quote_not_found"


def test_loose_literal_quote_uses_source_offsets():
    text = "Ratio (a+)+$  5"
    result = read_company(text, reply([{"field": "industry", "value": "(a+)+$ 5", "quote": "(a+)+$ 5"}]))
    field = result.fields[0]
    assert (field.start, field.end, field.quote) == (6, len(text), "(a+)+$  5")


@pytest.mark.parametrize("name", ["Al", "A", ".*", "(a+)+$", "[", "Jane Doe", "AxBx Smith"])
def test_keypeople_requires_literal_whole_names(name):
    result = read_company(
        "Also met A.B. Smith.", reply([{"field": "keypeople", "value": name, "quote": "Also met"}])
    )
    assert result.dropped[0].reason == "name_not_in_text"


def test_keypeople_checks_the_whole_text_and_keeps_name_commas():
    text = "Michael Rousseau succeeded Calin Rovinescu. Also met Powel Crosley, Jr. and A.B. Smith."
    names = "Michael Rousseau; Calin Rovinescu; Powel Crosley, Jr.; A.B. Smith"
    result = read_company(
        text, reply([{"field": "keypeople", "value": names, "quote": "Michael Rousseau succeeded"}])
    )
    assert result.fields[0].value == names
    empty = read_company(text, reply([{"field": "keypeople", "value": names, "quote": " "}]))
    assert empty.dropped[0].reason == "quote_not_found"
