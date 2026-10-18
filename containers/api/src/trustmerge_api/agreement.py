"""Decide whether two candidate values state the same fact.

The rules follow the strict comparison table of MaDI-Bench for the Companies task
(madi_bench/evaluation/fusion_rules.py): name, country and city compare as the same set
of words; assets and revenue agree within 2 %; founded compares the year; key people
compare as the same set of names after accent and case folding; industry must be identical.
Attributes without a rule fall back to identical after trimming and case folding.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

NUMERIC_TOLERANCE = 0.02


def is_missing(value: str | None) -> bool:
    return value is None or str(value).strip().lower() in {"", "nan", "none", "null"}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.casefold()


def word_set(value: str) -> frozenset[str]:
    return frozenset(re.sub(r"[^\w\s]", " ", _fold(value)).split())


def to_number(value: str) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


def year_of(value: str) -> str | None:
    match = re.search(r"\b(\d{4})\b", str(value))
    return match.group(1) if match else None


def name_set(value: str) -> frozenset[str]:
    parts = re.split(r"[|;,\n]", str(value))
    return frozenset(" ".join(word_set(p)) for p in parts if word_set(p))


def _same_words(a: str, b: str) -> bool:
    return word_set(a) == word_set(b)


def _within_tolerance(a: str, b: str) -> bool:
    x, y = to_number(a), to_number(b)
    if x is None or y is None:
        return _fold(str(a)).strip() == _fold(str(b)).strip()
    if x == y:
        return True
    return abs(x - y) <= NUMERIC_TOLERANCE * max(abs(x), abs(y))


def _same_year(a: str, b: str) -> bool:
    ya, yb = year_of(a), year_of(b)
    return ya is not None and ya == yb


def _same_names(a: str, b: str) -> bool:
    return name_set(a) == name_set(b)


def _identical(a: str, b: str) -> bool:
    return str(a).strip().casefold() == str(b).strip().casefold()


RULES: dict[str, Callable[[str, str], bool]] = {
    "name": _same_words,
    "country": _same_words,
    "city": _same_words,
    "assets": _within_tolerance,
    "revenue": _within_tolerance,
    "founded": _same_year,
    "keypeople": _same_names,
    "industry": _identical,
}


def values_agree(attribute: str, a: str | None, b: str | None) -> bool:
    """True when both values are present and state the same fact for this attribute."""
    if is_missing(a) or is_missing(b):
        return False
    return RULES.get(attribute, _identical)(str(a), str(b))
