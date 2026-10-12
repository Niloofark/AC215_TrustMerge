"""Append-only log of reviewer decisions, one JSON-lines file per run."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path


class DecisionStore:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self._lock = threading.Lock()

    def _path(self, run_id: str) -> Path:
        return self.state_dir / run_id / "decisions.jsonl"

    def append(self, run_id: str, decision: dict) -> dict:
        record = {
            "decision_id": uuid.uuid4().hex,
            "run_id": run_id,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            **decision,
        }
        path = self._path(run_id)
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def all(self, run_id: str) -> list[dict]:
        path = self._path(run_id)
        if not path.is_file():
            return []
        with self._lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def latest(self, run_id: str) -> dict[str, dict]:
        """Latest decision per cell. Later lines win."""
        latest: dict[str, dict] = {}
        for record in self.all(run_id):
            latest[record["cell_id"]] = record
        return latest

    def raw(self, run_id: str) -> str:
        path = self._path(run_id)
        return path.read_text(encoding="utf-8") if path.is_file() else ""
