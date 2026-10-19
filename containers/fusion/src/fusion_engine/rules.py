"""Conflict-resolution rules (the rule-based baseline).

These reproduce the heuristic families used by the MaDI-Bench pipelines
(voting, source trust, longest/shortest string, numeric aggregation, dates, set union).
Rule names match PyDI's conflict-resolution functions.

Every rule takes a list of Candidates for ONE attribute of ONE entity cluster and
returns (chosen_value, supporting_sources). It never invents a value except for
numeric aggregation (average/median), which can produce a value no source reported.
"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from dataclasses import dataclass
from statistics import median as _median
from typing import Callable

import pandas as pd


@dataclass(frozen=True)
class Candidate:
    value: str
    source: str
    record_id: str = ""
    source_date: str | None = None          # end of the source's temporal coverage (sources.json)
    match_probability: float | None = None  # from matching/pairs.csv; None on gold clusters
    weak: bool = False                       # ambiguous industry mapping: may be chosen, never counts as agreement


# ---------- value helpers ----------

def norm_text(v: str) -> str:
    """Comparison key for strings: case-folded, whitespace-collapsed."""
    return re.sub(r"\s+", " ", str(v)).strip().casefold()


def to_number(v: str) -> float | None:
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def to_date(v: str) -> pd.Timestamp | None:
    ts = pd.to_datetime(str(v), errors="coerce")
    return None if pd.isna(ts) else ts


def to_list(v: str) -> list[str]:
    """Parse list-valued cells such as '["A", "B"]', "['A', 'B']" or "A; B" / "A|B".
    Commas are NOT separators (names such as "Smith, John" stay whole), as in the MaDI-Bench comparator."""
    s = str(v).strip()
    if s.startswith("[") and s.endswith("]"):
        for loader in (json.loads, ast.literal_eval):
            try:
                items = loader(s)
            except (ValueError, SyntaxError):
                continue
            if isinstance(items, (list, tuple)):
                return [str(x).strip() for x in items if str(x).strip()]
    return [x.strip() for x in re.split(r"[;|]", s) if x.strip()]


def _sources_with(cands: list[Candidate], chosen: str, key=norm_text) -> list[str]:
    k = key(chosen)
    return sorted({c.source for c in cands if key(c.value) == k})


def _order_index(source: str, priority: list[str]) -> int:
    return priority.index(source) if source in priority else len(priority)


# ---------- rules ----------

def voting(cands: list[Candidate], priority: list[str]) -> tuple[str, list[str]]:
    """Most frequent value; ties broken by source priority."""
    counts = Counter(norm_text(c.value) for c in cands)
    best = max(counts.values())
    tied = [c for c in cands if counts[norm_text(c.value)] == best]
    winner = min(tied, key=lambda c: _order_index(c.source, priority))
    return winner.value, _sources_with(cands, winner.value)


def favour_sources(cands: list[Candidate], priority: list[str]) -> tuple[str, list[str]]:
    """Source trust: take the value of the highest-priority source that has one."""
    winner = min(cands, key=lambda c: _order_index(c.source, priority))
    return winner.value, _sources_with(cands, winner.value)


def longest_string(cands, priority):
    winner = max(cands, key=lambda c: (len(str(c.value)), -_order_index(c.source, priority)))
    return winner.value, _sources_with(cands, winner.value)


def shortest_string(cands, priority):
    winner = min(cands, key=lambda c: (len(str(c.value)), _order_index(c.source, priority)))
    return winner.value, _sources_with(cands, winner.value)


def _numeric(cands: list[Candidate]) -> list[tuple[float, Candidate]]:
    return [(n, c) for c in cands if (n := to_number(c.value)) is not None]


def _numeric_rule(agg: Callable[[list[float]], float]):
    def rule(cands, priority):
        nums = _numeric(cands)
        if not nums:
            return favour_sources(cands, priority)
        value = agg([n for n, _ in nums])
        support = sorted({c.source for n, c in nums if n == value})
        return (f"{value:.0f}" if float(value).is_integer() else str(value)), support
    return rule


average = _numeric_rule(lambda xs: sum(xs) / len(xs))
median = _numeric_rule(_median)
maximum = _numeric_rule(max)
minimum = _numeric_rule(min)


def _date_rule(pick_latest: bool):
    def rule(cands, priority):
        dated = [(d, c) for c in cands if (d := to_date(c.value)) is not None]
        if not dated:
            return favour_sources(cands, priority)
        d, winner = (max if pick_latest else min)(dated, key=lambda t: t[0])
        support = sorted({c.source for dd, c in dated if dd == d})
        return winner.value, support
    return rule


earliest = _date_rule(pick_latest=False)
most_recent = _date_rule(pick_latest=True)


def union(cands, priority):
    seen: dict[str, str] = {}
    for c in sorted(cands, key=lambda c: _order_index(c.source, priority)):
        for item in to_list(c.value):
            seen.setdefault(norm_text(item), item)
    # JSON list, the keypeople format of the team guide (docs/team_guide.md, section 6)
    return json.dumps(list(seen.values()), ensure_ascii=False), sorted({c.source for c in cands})


RULES: dict[str, Callable] = {
    "voting": voting,
    "favour_sources": favour_sources,
    "longest_string": longest_string,
    "shortest_string": shortest_string,
    "average": average,
    "median": median,
    "maximum": maximum,
    "minimum": minimum,
    "earliest": earliest,
    "most_recent": most_recent,
    "union": union,
}


def is_blank(v) -> bool:
    return v is None or str(v).strip() in ("", "nan", "None", "[]")


def apply_rule(rule: str, cands: list[Candidate], priority: list[str]) -> tuple[str | None, list[str]]:
    cands = [c for c in cands if not is_blank(c.value)]
    if not cands:
        return None, []
    return RULES[rule](cands, priority)
