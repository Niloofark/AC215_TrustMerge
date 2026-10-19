"""Decide whether two candidate values state the same fact.

The rules follow the strict comparison table of MaDI-Bench for the Companies task
(madi_bench/evaluation/fusion_rules.py): name, country and city compare as the same set
of words; assets and revenue agree within 2 %; founded compares the year; key people
compare as the same set of names after accent and case folding; industry must be identical.
Attributes without a rule fall back to identical after trimming and case folding.

`backing` answers a provenance question: which source values can a value credit as its sources?
It is the same rule, except for key people: fusion combines the names the sources list, so a list
is credited when every name it lists is in the value and the credited lists together give every
name. Confidence still uses values_agree: a combined list is backed by each of its sources by
construction, so that agreement would not tell a correct union from a wrong match.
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
    # Sorted: a frozenset's order changes with the hash seed, so joining it unsorted made the
    # same two lists match in one process and not in another.
    return frozenset(" ".join(sorted(word_set(p))) for p in parts if word_set(p))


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


def backing(attribute: str, values: list[str | None], target: str | None) -> list[bool]:
    """For each source value, whether the target value can credit it as a source.

    Key people: a list is credited when all its names are in the target and the credited lists
    together give every name in the target, so a name that no source lists credits no one.
    Other attributes, and an empty target list: values_agree.
    """
    wanted = name_set(str(target)) if attribute == "keypeople" and not is_missing(target) else None
    if not wanted:
        return [values_agree(attribute, value, target) for value in values]
    names = [frozenset() if is_missing(value) else name_set(str(value)) for value in values]
    credited = [bool(n) and n <= wanted for n in names]
    given = frozenset().union(*(n for n, ok in zip(names, credited, strict=True) if ok))
    return credited if given == wanted else [False] * len(values)
