"""Three-way decisions, candidate options, and evidence text for each cell."""

from __future__ import annotations

from dataclasses import dataclass

from .agreement import backing, is_missing, to_number, values_agree, year_of
from .runs import Cell

AUTO_ACCEPTED = "auto_accepted"
NEEDS_REVIEW = "needs_review"
UNRESOLVED = "unresolved"
REVIEWER_ACCEPTED = "reviewer_accepted"
REVIEWER_EDITED = "reviewer_edited"
REVIEWER_UNRESOLVED = "reviewer_unresolved"

ACTION_TO_STATUS = {
    "accept": REVIEWER_ACCEPTED,
    "edit": REVIEWER_EDITED,
    "unresolved": REVIEWER_UNRESOLVED,
}

# Automatic status -> the fusion engine's word for it, as the review log records it.
FUSION_DECISION = {AUTO_ACCEPTED: "accept", NEEDS_REVIEW: "review", UNRESOLVED: "unresolved"}


def auto_status(cell: Cell, threshold: float) -> str:
    """accept when confidence clears the threshold, unresolved when no source has a value."""
    if cell.confidence is None:
        return UNRESOLVED
    return AUTO_ACCEPTED if cell.confidence >= threshold else NEEDS_REVIEW


def is_current(cell: Cell, decision: dict) -> bool:
    """A decision applies only while the fused value it was made against is unchanged.

    Re-running the pipeline can change a fused value; the old decision is then stale and ignored.
    """
    return (decision.get("previous_value") or "") == cell.fused_value


def value_confidence(cell: Cell, status: str, value: str) -> float | None:
    """Confidence of the value that is actually exported.

    The cell's confidence describes the fused value. When a reviewer settled on another value,
    there is no model confidence for it, so none is reported.
    """
    if status.startswith("reviewer_") and not values_agree(cell.attribute, value, cell.fused_value):
        return None
    return cell.confidence


def final_state(cell: Cell, threshold: float, decision: dict | None) -> tuple[str, str]:
    """Return (status, value) after applying the latest reviewer decision, if any."""
    if decision is not None:
        status = ACTION_TO_STATUS[decision["action"]]
        value = "" if status == REVIEWER_UNRESOLVED else (decision.get("value") or "")
        return status, value
    status = auto_status(cell, threshold)
    return status, "" if status == UNRESOLVED else cell.fused_value


@dataclass
class Option:
    value: str
    sources: list[str]
    record_ids: list[str]
    support: int
    share: float
    score: float | None
    is_selected: bool


def options_for(cell: Cell) -> list[Option]:
    """Group the candidates of a cell into distinct values (equal under the attribute rule).

    Candidates group by the value fusion compared, so a source whose broad label maps to the value shows
    behind it. `support` and `share` count only the sources that state the value as it is, in line with
    the cell's support (one source per record id when a record has none; two records of one source are one
    source): such a mapped source is credited in `sources`, but it is no agreement."""
    present = [c for c in cell.candidates if not is_missing(c.value)]
    groups: list[list] = []
    for cand in present:
        for group in groups:
            if values_agree(cell.attribute, group[0].compared, cand.compared):
                group.append(cand)
                break
        else:
            groups.append([cand])

    n_sources = len({c.source or c.record_id for c in present})
    options = []
    for group in groups:
        scores = [c.score for c in group if c.score is not None]
        selected = values_agree(cell.attribute, group[0].compared, cell.fused_value)
        support = len(
            {
                c.source or c.record_id
                for c in group
                if values_agree(cell.attribute, c.value, group[0].compared)
            }
        )
        options.append(
            Option(
                # The selected option shows the fused text, so accepting it keeps the fused value.
                value=cell.fused_value if selected else group[0].compared,
                sources=sorted({c.source for c in group}),
                record_ids=[c.record_id for c in group],
                support=support,
                share=round(support / n_sources, 4) if n_sources else 0.0,
                score=max(scores) if scores else None,
                is_selected=selected,
            )
        )
    if cell.fused_value and not any(o.is_selected for o in options):
        # No source gives the fused value itself, for example an aggregate. A key-people list
        # that combines several sources' lists credits those sources; support stays 0, because
        # no source gives it whole (OptionOut.sources tells clients how to show it).
        backers = []
        if cell.attribute == "keypeople":
            credited = backing(cell.attribute, [c.compared for c in present], cell.fused_value)
            backers = [c for c, ok in zip(present, credited, strict=True) if ok]
        sources = sorted({c.source for c in backers})
        record_ids = [c.record_id for c in backers]
        options.append(Option(cell.fused_value, sources, record_ids, 0, 0.0, None, True))
    options.sort(key=lambda o: (not o.is_selected, -(o.score or 0.0), -o.support))
    return options


def broad_labels_note(cell: Cell) -> str | None:
    """Says which source labels fusion mapped to the selected value without counting them as agreement.

    A candidate whose own label does not agree with the selected value but whose compared value does:
    once per source and label, at most three listed; None when there is none."""
    seen: dict[tuple[str, str], None] = {}
    for c in cell.candidates:
        if is_missing(c.value) or values_agree(cell.attribute, c.value, cell.fused_value):
            continue
        if values_agree(cell.attribute, c.compared, cell.fused_value):
            seen[(c.source or c.record_id, c.value)] = None
    labels = [f"{source}'s label '{value}'" for source, value in sorted(seen)]
    if not labels:
        return None
    one = len(labels) == 1
    if len(labels) > 3:
        labels = [*labels[:3], f"{len(labels) - 3} more"]
    names = labels[0] if one else f"{', '.join(labels[:-1])} and {labels[-1]}"
    return (
        f"{names} {'is' if one else 'are'} broad; fusion maps {'it' if one else 'them'} to this "
        f"{cell.attribute}, so {'it doesn' if one else 'they don'}'t count as agreement."
    )


def evidence_for(cell: Cell, options: list[Option]) -> str:
    """One or two plain sentences that explain why the cell got its confidence."""
    if cell.n_sources == 0:
        return "No source provides a value for this attribute."
    if not cell.fused_value:
        provide = "1 source provides" if cell.n_sources == 1 else f"{cell.n_sources} sources provide"
        return f"{provide} a value, but the fusion step selected none."

    broad = broad_labels_note(cell)
    if cell.n_sources == 1:
        # A broad label the selected value is mapped from is the source's own value, so "gives a different
        # value" would contradict the note that follows.
        parts = []
        if cell.support:
            parts.append("The only source agrees with the selected value.")
        elif not broad:
            parts.append("The only source gives a different value.")
    else:
        parts = [f"{cell.support} of {cell.n_sources} sources agree with the selected value."]
    if broad:
        parts.append(broad)
    combined = next(
        (
            o
            for o in options
            if cell.attribute == "keypeople" and o.is_selected and not o.support and o.sources
        ),
        None,
    )
    if cell.support == 0 and combined:
        n = len(combined.sources)
        parts.append(f"No single source gives this list; it combines the names of {n} sources.")
    elif cell.support == 0 and not broad:
        parts.append("The selected value does not appear in any source.")
    # A value some source gives: an option backed by a source, apart from a combined key-people list. A
    # mapped option with no support of its own (a weak label) is still a value that source gave.
    distinct = [o for o in options if o is not combined and (o.support > 0 or o.sources)]
    if len(distinct) > 1:
        if cell.attribute in {"assets", "revenue"}:
            numbers = [n for n in (to_number(o.value) for o in distinct) if n]
            if len(numbers) > 1:
                spread = (max(numbers) - min(numbers)) / max(abs(x) for x in numbers)
                parts.append(f"Source values differ by up to {spread:.0%}.")
        elif cell.attribute == "founded":
            years = sorted(int(y) for y in (year_of(o.value) for o in distinct) if y)
            if len(years) > 1:
                parts.append(f"Source years differ by {years[-1] - years[0]} years.")
        else:
            parts.append(f"Sources give {len(distinct)} different values.")
    elif cell.n_sources == 1:
        parts.append("Only one source provides this value, so it cannot be cross-checked.")
    return " ".join(parts)
