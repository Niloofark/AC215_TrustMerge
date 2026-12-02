"""Append-only log of reviewer actions, one JSON-lines file per run: `<reviews_dir>/<run_id>.jsonl`.

Each line follows the team's review format (docs/shared_formats/review.schema.json, schema_version 1),
used for the decision-log export and, in MS5, for retraining. The format allows no other fields,
so the ids the app works with are derived when the log is read back: the cell id from cluster and
attribute, and the decision id from the line number.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TypedDict, Unpack

from pydantic import ValidationError

from .models import DecisionOut
from .runs import cell_id_for

logger = logging.getLogger("trustmerge.api")

SCHEMA_VERSION = 1


class ReviewFields(TypedDict):
    cluster_id: str
    attribute: str
    action: str
    final_value: str | None
    fusion_chosen_value: str | None
    fusion_decision: str
    reviewer: str
    comment: str | None


class DecisionLog(Protocol):
    def append(self, run_id: str, **decision: Unpack[ReviewFields]) -> dict[str, Any]: ...
    def all(self, run_id: str) -> list[dict[str, Any]]: ...
    def latest(self, run_id: str) -> dict[str, dict[str, Any]]: ...
    def raw(self, run_id: str) -> str: ...


def as_decision(review: dict, line: int) -> dict:
    """A logged review in the shape of the API's DecisionOut."""
    return {
        "decision_id": str(line),
        "run_id": review["run_id"],
        "cell_id": cell_id_for(review["cluster_id"], review["attribute"]),
        "cluster_id": review["cluster_id"],
        "attribute": review["attribute"],
        "action": review["action"],
        "value": review["final_value"],
        "previous_value": review["fusion_chosen_value"] or "",
        "fusion_decision": review["fusion_decision"],
        "reviewer": review["reviewer"],
        "note": review.get("comment"),
        "created_at": review["timestamp"],
    }


def review_record(
    run_id: str,
    *,
    cluster_id: str,
    attribute: str,
    action: str,
    final_value: str | None,
    fusion_chosen_value: str | None,
    fusion_decision: str,
    reviewer: str,
    comment: str | None,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "cluster_id": cluster_id,
        "attribute": attribute,
        "action": action,
        "final_value": final_value,
        "fusion_chosen_value": fusion_chosen_value,
        "fusion_decision": fusion_decision,
        "reviewer": reviewer,
        "comment": comment,
        "seconds_spent": None,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
    }


class ReviewLogFull(Exception):
    """The run's review log has reached its size limit (TM_REVIEW_LOG_MAX_BYTES)."""


class ReviewLog:
    def __init__(self, reviews_dir: Path, max_bytes: int | None = None):
        self.reviews_dir = reviews_dir
        # On the public deployment anyone can add reviews; the limit bounds the memory the log takes and the
        # time every read spends parsing it.
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def _path(self, run_id: str) -> Path:
        return self.reviews_dir / f"{run_id}.jsonl"

    def _text(self, path: Path) -> str:
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def append(
        self,
        run_id: str,
        *,
        cluster_id: str,
        attribute: str,
        action: str,
        final_value: str | None,
        fusion_chosen_value: str | None,
        fusion_decision: str,
        reviewer: str,
        comment: str | None,
    ) -> dict:
        """Log one review and return it as `as_decision` reads it back.

        Raises ReviewLogFull, and writes nothing, when the line would grow the log past max_bytes.
        """
        review = review_record(
            run_id,
            cluster_id=cluster_id,
            attribute=attribute,
            action=action,
            final_value=final_value,
            fusion_chosen_value=fusion_chosen_value,
            fusion_decision=fusion_decision,
            reviewer=reviewer,
            comment=comment,
        )
        path = self._path(run_id)
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            text = self._text(path)
            # Start on a new line even if another writer left the last line unfinished.
            prefix = "\n" if text and not text.endswith("\n") else ""
            entry = prefix + json.dumps(review, ensure_ascii=False) + "\n"
            if self.max_bytes is not None:
                size = len(text.encode("utf-8")) + len(entry.encode("utf-8"))
                if size > self.max_bytes:
                    raise ReviewLogFull(run_id)
            line = (text + prefix).count("\n") + 1
            with path.open("a", encoding="utf-8") as fh:
                fh.write(entry)
        return as_decision(review, line)

    def all(self, run_id: str) -> list[dict]:
        """Every readable review, in order. Ids are physical line numbers, so they stay stable.

        Lines end at "\n" only: the UTF-8 JSON leaves U+2028, U+2029 and U+0085 unescaped,
        and str.splitlines() would break a review apart at them.
        """
        path = self._path(run_id)
        with self._lock:
            lines = self._text(path).split("\n")
        decisions = []
        for line, text in enumerate(lines, start=1):
            if not text.strip():
                continue
            try:
                # Validate as the API returns it, so a line outside the format (an unknown action,
                # a number where text belongs) is skipped instead of failing the whole run.
                decision = DecisionOut.model_validate(as_decision(json.loads(text), line))
                decisions.append(decision.model_dump())
            except (json.JSONDecodeError, KeyError, TypeError, AttributeError, ValidationError) as exc:
                logger.warning("skipping unreadable review at %s:%d: %s", path, line, exc)
        return decisions

    def latest(self, run_id: str) -> dict[str, dict]:
        """Latest review per cell. Later lines win."""
        latest: dict[str, dict] = {}
        for decision in self.all(run_id):
            latest[decision["cell_id"]] = decision
        return latest

    def raw(self, run_id: str) -> str:
        path = self._path(run_id)
        return path.read_text(encoding="utf-8") if path.is_file() else ""
