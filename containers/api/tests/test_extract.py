import json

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


def test_limiter_window_expires_with_fake_clock():
    now = [0.0]
    limiter = Limiter(1, clock=lambda: now[0])
    assert limiter.acquire() is None
    limiter.slots.release()
    assert limiter.acquire() == 60
    now[0] = 61.0
    assert limiter.acquire() is None
