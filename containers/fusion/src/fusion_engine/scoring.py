"""Value scoring with the official MaDI-Bench comparator.

Uses the vendored, unchanged MaDI-Bench code (fusion_engine._madi, pinned commit in config.MADI_COMMIT):
STRICT_RULES["companies"] for the comparison and symmetric_prep for value preparation, exactly as
madi_bench.evaluation.fusion_score does. Lily's tm-eval reports the official numbers with the same code;
tests/test_scoring_equivalence.py checks that fusion's cell scoring reproduces score_fusion.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Protocol

import pandas as pd

from ._madi import fusion_rules as madi_rules
from ._madi.fusion_gold import canon_scalar_str, symmetric_prep
from .config import DOMAIN


class Scorer(Protocol):
    def is_correct(self, attribute: str, predicted: str | None, gold) -> bool: ...


class MadiScorer:
    """Is a fused value correct against a (prepared) gold value? A missing fused value is wrong."""

    def __init__(self, domain: str = DOMAIN):
        self.domain = domain
        self._cmp = {a: madi_rules.comparator_for(domain, a) for a, _, _ in madi_rules.rules_for(domain)}

    def prep(self, attribute: str, value):
        if value is None:
            return None
        return symmetric_prep(pd.DataFrame({attribute: [value]}, dtype=object), self.domain)[attribute].iloc[0]

    def is_correct(self, attribute: str, predicted, gold) -> bool:
        if predicted is None or madi_rules.is_missing(predicted):
            return False
        compare = self._cmp.get(attribute, madi_rules.exact_match)
        try:
            return bool(compare(self.prep(attribute, predicted), gold))
        except Exception:  # noqa: BLE001 — as the benchmark: a comparator that cannot read the value says wrong
            return False


def _light_prep(attribute: str, value):
    """The companies part of MaDI-Bench's symmetric_prep, for one value (no DataFrame, fast)."""
    if attribute == "founded":
        return canon_scalar_str(value)
    if attribute in ("assets", "revenue") and isinstance(value, str) and ("e" in value or "E" in value):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return value
    return value


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()


def _word_set(text: str) -> frozenset[str]:
    return frozenset(re.sub(r"[^\w\s]", " ", _fold(text)).split())


def _person_names(value) -> frozenset[str]:
    """Key-people names as the app compares them (containers/api, agreement.py `name_set`, copied, not imported):
    split on | ; , and new lines, drop punctuation, fold case and accents, and treat each name as its set of words
    (so "J. Smith" = "J Smith" and "Smith John" = "John Smith"). Words are sorted, as in PR #14."""
    if isinstance(value, (list, tuple, set)):
        value = "|".join(str(v) for v in value)
    parts = re.split(r"[|;,\n]", str(value))
    return frozenset(" ".join(sorted(_word_set(p))) for p in parts if _word_set(p))


def values_agree(attribute: str, candidate, fused) -> bool:
    """Does a source's value state the same fact as the fused value?

    Same rules as the app's agreement check (containers/api, agreement.py), which follow the MaDI-Bench
    strict comparators: same words for name/country/city (case and accents folded, so "Crédit" = "Credit"), within 2% for assets/revenue, same year for
    founded, identical industry. For keypeople a source agrees only when its list has the same names as the
    fused list, with names cleaned exactly as the app does (see _person_names). A combined (union) list therefore counts only sources that already listed every name, so
    two sources with different people do not make a confident value (the app's rule, PR #14).
    """
    if candidate is None or fused is None or madi_rules._blank(candidate) or madi_rules._blank(fused):
        return False
    if attribute == "keypeople":
        names = _person_names(candidate)
        return bool(names) and names == _person_names(fused)
    if attribute in ("name", "country", "city"):  # same set of words after folding case and accents, as the app
        words = _word_set(str(candidate))
        return bool(words) and words == _word_set(str(fused))
    compare = madi_rules.comparator_for(DOMAIN, attribute)
    try:
        return bool(compare(_light_prep(attribute, fused), _light_prep(attribute, candidate)))
    except Exception:  # noqa: BLE001 - unreadable value: no agreement
        return False


def lenient_match(attribute: str, value, gold) -> bool:
    """Loose comparison used ONLY by error analysis to find the correct value in raw, un-normalized
    source values (wrong scale, casing, punctuation, list format). Never used for reported accuracy."""
    import re
    if value is None or gold is None or str(value).strip() == "":
        return False
    if attribute in ("assets", "revenue"):
        try:
            v, g = float(str(value).replace(",", "")), float(str(gold).replace(",", ""))
        except ValueError:
            return False
        return any(abs(v * s - g) <= 0.02 * max(abs(v * s), abs(g), 1.0) for s in (1, 1e3, 1e6, 1e9))
    if attribute == "founded":
        a, b = re.findall(r"\d{4}", str(value)), re.findall(r"\d{4}", str(gold))
        return bool(a and b and a[0] == b[0])

    def tokens(x):
        return set(re.sub(r"[^\w\s]", " ", str(x).casefold()).split())
    if attribute == "keypeople":
        items = gold if isinstance(gold, (list, tuple, set)) else madi_rules.parse_list_literal(gold)
        items = items if isinstance(items, (list, tuple, set)) else [items]
        return any(tokens(p) and tokens(p) <= tokens(value) for p in items)
    gt, vt = tokens(gold), tokens(value)
    return bool(gt) and (gt <= vt or vt <= gt) and len(gt & vt) > 0
