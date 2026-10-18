"""Target schema loading and a simple column-to-attribute mapping suggester.

The suggester backs the "upload sources" screen. It is a placeholder for MS2: the real
schema matching runs upstream with PyDI. It scores each uploaded column against every
target attribute by name similarity and known aliases, and proposes the best match.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

# Column names seen in the three MaDI-Bench company sources and common variants.
ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("company", "company name", "organisation", "organization", "label", "title"),
    "founded": (
        "founding date",
        "founding year",
        "year founded",
        "foundation",
        "established",
        "inception",
    ),
    "country": ("headquarters country", "hq country", "nation", "location country", "country code"),
    "city": ("headquarters", "hq", "hq city", "location city", "locality", "town"),
    "industry": ("sector", "industry name", "gics", "business", "category"),
    "assets": ("total assets", "asset", "assets usd"),
    "revenue": ("sales", "income", "turnover", "revenues", "total revenue"),
    "keypeople": ("key people", "key persons", "ceo", "founders", "executives", "people"),
}

MIN_MAPPING_SCORE = 0.6


@dataclass(frozen=True)
class TargetAttribute:
    name: str
    title: str
    type: str
    description: str
    required: bool


@lru_cache(maxsize=8)
def load_target_schema(path: Path) -> tuple[TargetAttribute, ...]:
    """Return the target attributes, skipping the record identifier."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    required = set(doc.get("required", []))
    attrs = []
    for name, spec in doc.get("properties", {}).items():
        if name == "id":
            continue
        attrs.append(
            TargetAttribute(
                name=name,
                title=spec.get("title", name),
                type=spec.get("type", "string"),
                description=spec.get("description", ""),
                required=name in required,
            )
        )
    return tuple(attrs)


def _norm(label: str) -> str:
    label = re.sub(r"([a-z])([A-Z])", r"\1 \2", label)  # camelCase -> camel Case
    return re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()


def score_column(column: str, attribute: TargetAttribute) -> float:
    """Similarity in [0, 1] between a source column label and a target attribute."""
    col = _norm(column)
    if not col:
        return 0.0
    names = {_norm(attribute.name), _norm(attribute.title)}
    names.update(_norm(a) for a in ALIASES.get(attribute.name, ()))
    best = 0.0
    for candidate in names:
        if col == candidate:
            return 1.0
        ratio = SequenceMatcher(None, col, candidate).ratio()
        if candidate and (candidate in col.split() or col in candidate.split()):
            ratio = max(ratio, 0.85)
        best = max(best, ratio)
    return round(best, 3)


def suggest_mapping(
    columns: list[str], attributes: tuple[TargetAttribute, ...]
) -> dict[str, tuple[str | None, float]]:
    """Map each column to its best target attribute, or None when nothing scores high enough.

    Each target attribute is assigned to at most one column (the highest-scoring one).
    """
    scored = []
    for col in columns:
        for attr in attributes:
            scored.append((score_column(col, attr), col, attr.name))
    scored.sort(key=lambda t: t[0], reverse=True)

    result: dict[str, tuple[str | None, float]] = {c: (None, 0.0) for c in columns}
    used_attrs: set[str] = set()
    used_cols: set[str] = set()
    for score, col, attr in scored:
        if score < MIN_MAPPING_SCORE:
            break
        if col in used_cols or attr in used_attrs:
            continue
        result[col] = (attr, score)
        used_cols.add(col)
        used_attrs.add(attr)
    return result
