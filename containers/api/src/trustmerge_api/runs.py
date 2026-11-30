"""Load fusion runs from disk.

A run is a folder `<runs_dir>/<run_id>/` that the fusion step writes:

    fused.csv        required  one row per entity: `_id` (the cluster id) and target attributes
    candidates.csv   optional  one row per (cluster, attribute, source record):
                               cluster_id, attribute, record_id, source, value[, score][, fusion_value]
                               `score` is a model probability that the candidate is correct
                               (MS3); without it the API uses source agreement as confidence
                               `fusion_value` is the GICS industry fusion compared when `value` keeps the
                               source's own broad ("weak") label, which must not count as agreement. Support
                               and agreement confidence compare `value`; the model score, the options and
                               the provenance use `fusion_value` where it is not empty
    membership.csv   optional  record_id, source, cluster_id
    scores.json      optional  output of madi-score-fusion (keys: validation, test)
    run.json         optional  {"method", "description", "created_at", "threshold", ...}
                               `threshold` is the run's default auto-accept threshold (fusion writes
                               the one its decisions used). null means fusion accepted nothing at the
                               run's tolerance, so the run defaults to ACCEPT_NOTHING; without the key
                               (older runs) the server default applies

Run folders are treated as read-only, and other files in them (such as the fusion container's
fusion_decisions.jsonl and metrics.json) are ignored. Reviewer decisions live in the reviews folder,
so pipeline outputs stay reproducible and versioned by DVC.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .agreement import is_missing, values_agree
from .schema import TargetAttribute

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
RUN_FILES = ("fused.csv", "candidates.csv", "membership.csv", "scores.json", "run.json")
# Default of a run whose run.json has "threshold": null, where fusion's decisions accept nothing at the
# run's tolerance. Agreement confidence stays below 1; a model score is 1.0 only if rounded up from 0.99995.
ACCEPT_NOTHING = 1.0
CONFIDENCE_MODEL = "model"
CONFIDENCE_AGREEMENT = "agreement"


class RunNotFound(KeyError):
    pass


class InvalidRun(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    record_id: str
    source: str
    value: str  # as the source wrote it; what counts as agreement, and the candidate's shown value
    score: float | None = None
    fusion_value: str = ""  # the value fusion compared when it differs from `value` (a weak label)

    @property
    def compared(self) -> str:
        """The value fusion compared: `fusion_value` when there is one, else `value`.

        The model scored this value, and the options, provenance and accept use it. It does not count as
        agreement: a weak label maps to it, but the source did not state it."""
        return self.value if is_missing(self.fusion_value) else self.fusion_value


@dataclass
class Cell:
    cell_id: str
    entity_key: str
    cluster_id: str
    attribute: str
    fused_value: str
    candidates: list[Candidate]
    support: int
    n_sources: int
    confidence: float | None
    confidence_source: str


@dataclass
class Entity:
    entity_key: str
    cluster_id: str
    name: str
    sources: list[str]
    record_ids: list[str]
    cells: dict[str, Cell] = field(default_factory=dict)


@dataclass
class Run:
    run_id: str
    path: Path
    is_sample: bool
    meta: dict
    scores: dict | None
    attributes: list[str]
    entities: list[Entity]
    cells: dict[str, Cell]
    source_counts: dict[str, int]
    confidence_source: str
    threshold: float | None = None  # run.json's default auto-accept threshold; None when run.json has no key
    # A run made by the upload pipeline: the source it added, where it was started, and that source's columns
    # with the attribute each was mapped to (None when run.json does not say, or says it malformed)
    added_source: str | None = None
    started_from: str | None = None
    added_source_columns: list[tuple[str, str | None]] | None = None


def added_source_meta(meta: dict) -> tuple[str | None, str | None, list[tuple[str, str | None]] | None]:
    """run.json's added_source, started_from and added_source_columns, as far as they are well formed.

    A malformed value is dropped, never an error: the run is still a valid run without them."""
    source = meta.get("added_source")
    if not (isinstance(source, str) and source):
        return None, None, None
    started_from = meta.get("started_from") if meta.get("started_from") in ("app", "terminal") else None
    raw = meta.get("added_source_columns")
    columns = None
    if isinstance(raw, list):
        columns = [
            (c["name"], c.get("attribute") if isinstance(c.get("attribute"), str) else None)
            for c in raw
            if isinstance(c, dict) and isinstance(c.get("name"), str)
        ]
    return source, started_from, columns


def entity_key_for(cluster_id: str) -> str:
    return hashlib.sha1(cluster_id.encode("utf-8")).hexdigest()[:10]


def cell_id_for(cluster_id: str, attribute: str) -> str:
    return f"{entity_key_for(cluster_id)}.{attribute}"


def agreement_confidence(support: int, n_sources: int) -> float:
    """Laplace-smoothed share of sources that agree with the fused value.

    One agreeing source gives 0.67, two of two 0.75, three of three 0.8, one of two 0.5.
    This is the MS2 placeholder; MS3 replaces it with calibrated model scores.
    """
    return (support + 1) / (n_sources + 2)


def _read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding_errors="replace")


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidRun(f"{path} is not valid JSON: {exc}") from None


def _score(raw: str) -> float | None:
    if is_missing(raw):
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _parse_list(raw: str) -> list[str]:
    """Parse PyDI's `_fusion_sources` cell, written as a Python/JSON list or `|`-separated."""
    raw = (raw or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            parsed = ast.literal_eval(raw)  # literal_eval only parses literals, never code
        except (ValueError, SyntaxError):
            parsed = None
        if isinstance(parsed, (list, tuple)):
            return [str(x) for x in parsed if not is_missing(str(x))]
    return [p.strip() for p in raw.split("|") if p.strip()]


def build_cell(
    entity_key: str, cluster_id: str, attribute: str, fused_value: str, candidates: list[Candidate]
) -> Cell:
    present = [c for c in candidates if not is_missing(c.value)]
    agreeing = [c for c in present if values_agree(attribute, c.value, fused_value)]
    scores = [c.score for c in present if c.score is not None]
    # Count sources, not records: two DBpedia records in one cluster are one source.
    present_sources = {c.source or c.record_id for c in present}
    agreeing_sources = {c.source or c.record_id for c in agreeing}

    if is_missing(fused_value):
        fused_value = ""
        confidence = None if not present else 0.0
    elif scores:
        # The model also scored a weak label for the value fusion compared, so that score counts although the
        # label is no agreement (support and agreement confidence leave it out, as fusion does).
        confidence = max(
            (
                c.score
                for c in present
                if c.score is not None and values_agree(attribute, c.compared, fused_value)
            ),
            default=0.0,
        )
    else:
        confidence = agreement_confidence(len(agreeing_sources), len(present_sources))

    return Cell(
        cell_id=cell_id_for(cluster_id, attribute),
        entity_key=entity_key,
        cluster_id=cluster_id,
        attribute=attribute,
        fused_value=fused_value,
        candidates=candidates,
        support=len(agreeing_sources),
        n_sources=len(present_sources),
        confidence=None if confidence is None else round(float(confidence), 4),
        confidence_source=CONFIDENCE_MODEL if scores else CONFIDENCE_AGREEMENT,
    )


def load_run(path: Path, attributes: tuple[TargetAttribute, ...], is_sample: bool = False) -> Run:
    fused_path = path / "fused.csv"
    if not fused_path.is_file():
        raise InvalidRun(f"{path} has no fused.csv")
    fused = _read_csv(fused_path)
    if "_id" not in fused.columns:
        raise InvalidRun(f"{fused_path} has no _id column")

    if fused["_id"].duplicated().any():
        raise InvalidRun(f"{fused_path} has duplicate _id values")
    meta = _read_json(path / "run.json") if (path / "run.json").is_file() else {}
    scores = _read_json(path / "scores.json") if (path / "scores.json").is_file() else None
    if not isinstance(meta, dict):
        raise InvalidRun(f"{path / 'run.json'} must hold a JSON object")
    threshold = meta.get("threshold")
    if "threshold" in meta and threshold is None:
        threshold = ACCEPT_NOTHING
    elif threshold is not None and (
        isinstance(threshold, bool) or not isinstance(threshold, int | float) or not 0.0 <= threshold <= 1.0
    ):
        raise InvalidRun(f"{path / 'run.json'}: threshold must be a number from 0 to 1, or null")
    if scores is not None and not (
        isinstance(scores, dict) and all(isinstance(v, dict) for v in scores.values())
    ):
        raise InvalidRun(f"{path / 'scores.json'} must map each split to an object")
    attr_names = [a.name for a in attributes]

    candidates_by_cell: dict[tuple[str, str], list[Candidate]] = {}
    members: dict[str, dict[str, str]] = {}  # cluster_id -> record_id -> source
    cand_path = path / "candidates.csv"
    if cand_path.is_file():
        cand = _read_csv(cand_path)
        missing = {"cluster_id", "attribute", "record_id", "source", "value"} - set(cand.columns)
        if missing:
            raise InvalidRun(f"{cand_path} lacks columns {sorted(missing)}")
        has_score = "score" in cand.columns
        has_fusion_value = "fusion_value" in cand.columns
        for row in cand.itertuples(index=False):
            c = Candidate(
                record_id=row.record_id,
                source=row.source,
                value=row.value,
                score=_score(row.score) if has_score else None,
                fusion_value=row.fusion_value if has_fusion_value else "",
            )
            candidates_by_cell.setdefault((row.cluster_id, row.attribute), []).append(c)
            members.setdefault(row.cluster_id, {})[row.record_id] = row.source

    mem_path = path / "membership.csv"
    if mem_path.is_file():
        membership = _read_csv(mem_path)
        missing = {"record_id", "source", "cluster_id"} - set(membership.columns)
        if missing:
            raise InvalidRun(f"{mem_path} lacks columns {sorted(missing)}")
        for row in membership.itertuples(index=False):
            members.setdefault(row.cluster_id, {})[row.record_id] = row.source
    elif "_fusion_sources" in fused.columns:
        for cid, raw in zip(fused["_id"], fused["_fusion_sources"], strict=True):
            for rid in _parse_list(raw):
                members.setdefault(cid, {}).setdefault(rid, "")

    entities: list[Entity] = []
    cells: dict[str, Cell] = {}
    source_records: dict[str, set[str]] = {}
    any_model_score = False
    for row in fused.to_dict(orient="records"):
        cluster_id = row["_id"]
        key = entity_key_for(cluster_id)
        record_map = members.get(cluster_id, {})
        for rid, src in record_map.items():
            if src:
                source_records.setdefault(src, set()).add(rid)
        entity = Entity(
            entity_key=key,
            cluster_id=cluster_id,
            name=row.get("name", "") or cluster_id,
            sources=sorted({s for s in record_map.values() if s}),
            record_ids=sorted(record_map),
        )
        for attr in attr_names:
            cell = build_cell(
                key,
                cluster_id,
                attr,
                row.get(attr, ""),
                candidates_by_cell.get((cluster_id, attr), []),
            )
            any_model_score |= cell.confidence_source == CONFIDENCE_MODEL
            entity.cells[attr] = cell
            cells[cell.cell_id] = cell
        entities.append(entity)

    return Run(
        run_id=path.name,
        path=path,
        is_sample=is_sample,
        meta=meta,
        scores=scores,
        attributes=attr_names,
        entities=entities,
        cells=cells,
        source_counts={s: len(ids) for s, ids in sorted(source_records.items())},
        confidence_source=CONFIDENCE_MODEL if any_model_score else CONFIDENCE_AGREEMENT,
        threshold=None if threshold is None else float(threshold),
        **dict(
            zip(
                ("added_source", "started_from", "added_source_columns"), added_source_meta(meta), strict=True
            )
        ),
    )


class RunRepository:
    """Discovers run folders and caches parsed runs until their files change."""

    def __init__(
        self,
        runs_dir: Path,
        sample_dir: Path | None,
        attributes: tuple[TargetAttribute, ...],
        app_runs_dir: Path | None = None,
    ):
        self.runs_dir = runs_dir
        self.sample_dir = sample_dir
        self.app_runs_dir = app_runs_dir
        self.attributes = attributes
        self._cache: dict[str, tuple[tuple, Run]] = {}
        self._lock = threading.Lock()

    def _locations(self) -> dict[str, tuple[Path, bool]]:
        found: dict[str, tuple[Path, bool]] = {}
        # Samples, then runs the app's worker published, then the team's runs: a later folder wins.
        for base, is_sample in ((self.sample_dir, True), (self.app_runs_dir, False), (self.runs_dir, False)):
            if base is None or not base.is_dir():
                continue
            for child in sorted(base.iterdir()):
                if child.is_dir() and RUN_ID_PATTERN.match(child.name) and (child / "fused.csv").is_file():
                    found[child.name] = (child, is_sample)
        return found

    def list_ids(self) -> list[str]:
        return list(self._locations())

    @staticmethod
    def _signature(path: Path) -> tuple:
        return tuple(
            (name, (path / name).stat().st_mtime_ns) for name in RUN_FILES if (path / name).is_file()
        )

    def get(self, run_id: str) -> Run:
        if not RUN_ID_PATTERN.match(run_id):
            raise RunNotFound(run_id)
        location = self._locations().get(run_id)
        if location is None:
            raise RunNotFound(run_id)
        path, is_sample = location
        signature = (str(path), self._signature(path))
        with self._lock:
            cached = self._cache.get(run_id)
            if cached and cached[0] == signature:
                return cached[1]
            run = load_run(path, self.attributes, is_sample=is_sample)
            self._cache[run_id] = (signature, run)
            return run
