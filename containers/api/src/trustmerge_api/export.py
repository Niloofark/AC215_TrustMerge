"""Consolidated CSV export with per-value status, confidence, and provenance."""

from __future__ import annotations

import csv
import io

from .agreement import backing, to_number
from .review import REVIEWER_EDITED, final_state, value_confidence
from .runs import Run

FORMULA_PREFIXES = ("=", "+", "@", "\t", "\r")


def spreadsheet_safe(text: str) -> str:
    """Stop spreadsheet apps from running a cell as a formula (CSV injection).

    Negative numbers stay as they are; any other text starting with a formula character
    gets a leading apostrophe.
    """
    if text.startswith(FORMULA_PREFIXES) or (text.startswith("-") and to_number(text) is None):
        return "'" + text
    return text


def export_csv(run: Run, threshold: float, decisions: dict[str, dict]) -> str:
    """One row per entity. For each attribute: value, status, confidence, and source records.

    `<attr>_sources` lists the source records behind the exported value (for key people, the lists it
    combines; see agreement.backing), or `reviewer` when a reviewer typed a value that no source
    provides. A source's value is the one fusion compared (Candidate.compared), so a source whose broad
    industry label fusion maps to the exported value is listed although it does not count as agreement;
    agreement is in `<attr>_confidence` and the cell's evidence.
    """
    header = ["entity_key", "cluster_id", "member_records"]
    for attr in run.attributes:
        header += [attr, f"{attr}_status", f"{attr}_confidence", f"{attr}_sources"]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for entity in run.entities:
        row = [entity.entity_key, entity.cluster_id, "|".join(entity.record_ids)]
        for attr in run.attributes:
            cell = entity.cells[attr]
            status, value = final_state(cell, threshold, decisions.get(cell.cell_id))
            credited = backing(attr, [c.compared for c in cell.candidates], value)
            agreeing = [c.record_id for c, ok in zip(cell.candidates, credited, strict=True) if ok]
            if status == REVIEWER_EDITED and not agreeing:
                agreeing = ["reviewer"]
            conf = value_confidence(cell, status, value)
            row += [value, status, "" if conf is None else f"{conf:.4f}", "|".join(agreeing)]
        writer.writerow([spreadsheet_safe(field) for field in row])
    return buf.getvalue()
