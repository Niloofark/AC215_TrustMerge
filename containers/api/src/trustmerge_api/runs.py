"""Load fusion runs from disk.

A run is a folder `<run_id>/` with a `fused.csv`: one row per entity, `_id` (the cluster id)
and the target attributes. Two layouts add to it.

Runs written by the fusion container (`data/fusion/<run_id>/`, docs/team_guide.md):

    fusion_decisions.jsonl  one engine decision per (cluster, attribute): confidence,
                            supporting sources, and the threshold chosen for an error tolerance.
                            The API shows these instead of computing its own confidence.
    candidates.parquet      one row per (cluster, attribute, source record):
                            cluster_id, attribute, value, source, record_id, ...
    manifest.json           method, clusters, split, created_utc, code and data versions
    metrics.json            `official` holds the benchmark scores of a gold split

Other runs, such as imported pipeline output (`data/runs/<run_id>/`):

    candidates.csv   optional  one row per (cluster, attribute, source record):
                               cluster_id, attribute, record_id, source, value[, score]
                               `score` is a model probability that the candidate is correct
                               (MS3); without it the API uses source agreement as confidence
    membership.csv   optional  record_id, source, cluster_id
    scores.json      optional  output of madi-score-fusion (keys: validation, test)
    run.json         optional  {"method", "description", "created_at", ...}

Run folders are treated as read-only. Reviews live in their own folder instead,
so pipeline outputs stay reproducible and versioned by DVC.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import math
import re
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

import pandas as pd

from .agreement import is_missing, values_agree
from .schema import TargetAttribute

logger = logging.getLogger("trustmerge.api")

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
FUSION_DECISIONS = "fusion_decisions.jsonl"
RUN_FILES = (
    "fused.csv",
    "candidates.csv",
    "membership.csv",
    "scores.json",
    "run.json",
    FUSION_DECISIONS,
    "candidates.parquet",
    "manifest.json",
    "metrics.json",
)
# A folder is listed as a run once these files exist. The fusion container writes manifest.json
# last, so a run it is still writing is not listed yet.
RUN_MARKERS = ("fused.csv",)
FUSION_RUN_MARKERS = ("fused.csv", FUSION_DECISIONS, "manifest.json")
CANDIDATE_COLUMNS = ("cluster_id", "attribute", "record_id", "source", "value")
DECISION_FIELDS = ("cluster_id", "attribute", "threshold", "tolerance")
GOLD_SPLITS = ("validation", "test")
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
    value: str
    score: float | None = None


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


@dataclass(frozen=True)
class EngineThreshold:
    """The auto-accept threshold the fusion engine chose for an error tolerance.

    `threshold` is None when no threshold meets the tolerance, so nothing is auto-accepted.
    """

    threshold: float | None
    tolerance: float | None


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
    engine: EngineThreshold | None = None  # set for runs written by the fusion container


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


def _read_json_object(path: Path) -> dict:
    """The JSON object in `path`, or {} when the file does not exist."""
    if not path.is_file():
        return {}
    data = _read_json(path)
    if not isinstance(data, dict):
        raise InvalidRun(f"{path} must hold a JSON object")
    return data


def _read_parquet(path: Path) -> pd.DataFrame:
    try:
        return pd.read_parquet(path)
    except (OSError, ValueError) as exc:  # pyarrow's ArrowInvalid is a ValueError
        raise InvalidRun(f"{path} is not a readable parquet file: {exc}") from None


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
        confidence = max((c.score for c in agreeing if c.score is not None), default=0.0)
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


def engine_cell(cell: Cell, decision: dict) -> Cell:
    """Replace the API's own confidence with the fusion engine's decision for this cell.

    Support is the engine's supporting sources, so the evidence text matches its confidence.
    A blank fused value keeps the API's own treatment: it is never auto-accepted.
    """
    if not cell.fused_value:
        return cell
    sources = {s for view in decision.get("candidates") or [] for s in view.get("sources") or []}
    calibrated = decision.get("confidence_type") == "calibrated"
    confidence = decision.get("confidence")
    return replace(
        cell,
        # As written: the engine decided on this number, so rounding could flip its decision.
        confidence=None if confidence is None else float(confidence),
        support=len(decision.get("supporting_sources") or []),
        n_sources=len(sources),
        confidence_source=CONFIDENCE_MODEL if calibrated else CONFIDENCE_AGREEMENT,
    )


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_text_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _check_engine_decision(path: Path, record: object) -> dict:
    """The record, if the fields the API reads have the types the fusion container writes."""
    if not isinstance(record, dict):
        raise InvalidRun(f"{path}: every line must be a JSON object")
    missing = [f for f in DECISION_FIELDS if f not in record]
    if missing:
        raise InvalidRun(f"{path}: a line lacks {missing}")
    views = record.get("candidates") or []
    valid = {
        "confidence": record.get("confidence") is None or _is_number(record["confidence"]),
        "threshold": record["threshold"] is None or _is_number(record["threshold"]),
        "tolerance": record["tolerance"] is None or _is_number(record["tolerance"]),
        "supporting_sources": _is_text_list(record.get("supporting_sources") or []),
        "candidates": isinstance(views, list)
        and all(isinstance(v, dict) and _is_text_list(v.get("sources") or []) for v in views),
    }
    malformed = [field for field, ok in valid.items() if not ok]
    if malformed:
        where = f"{record['cluster_id']}/{record['attribute']}"
        raise InvalidRun(f"{path}: {where} has malformed {malformed}")
    return record


def _read_engine_decisions(path: Path) -> tuple[dict[tuple[str, str], dict], EngineThreshold]:
    decisions: dict[tuple[str, str], dict] = {}
    thresholds: set[tuple[float | None, float | None]] = set()
    try:
        # Split on "\n" only: UTF-8 JSON can hold U+2028 or U+0085, which splitlines() breaks on.
        lines = path.read_text(encoding="utf-8").split("\n")
        records = [json.loads(line) for line in lines if line.strip()]
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidRun(f"{path} is not valid JSON lines: {exc}") from None
    if not records:
        raise InvalidRun(f"{path} has no decisions")
    for raw in records:
        record = _check_engine_decision(path, raw)
        decisions[(str(record["cluster_id"]), str(record["attribute"]))] = record
        thresholds.add((record["threshold"], record["tolerance"]))
    if len(thresholds) > 1:
        raise InvalidRun(f"{path} mixes thresholds {sorted(thresholds, key=str)}")
    threshold, tolerance = thresholds.pop()
    return decisions, EngineThreshold(threshold=threshold, tolerance=tolerance)


def _fusion_meta(path: Path) -> tuple[dict, dict | None]:
    """Run metadata from manifest.json, and benchmark scores from metrics.json."""
    manifest = _read_json_object(path / "manifest.json")
    metrics = _read_json_object(path / "metrics.json")
    method, clusters, split = (manifest.get(k) for k in ("method", "clusters", "split"))
    description = ""
    if clusters and split:
        description = f"{str(clusters).capitalize()} clusters, " + (
            "no gold split." if split == "none" else f"{split} split."
        )
    meta = {
        "method": f"Fusion engine: {method} rules" if method else path.name,
        "description": description,
        "created_at": manifest.get("created_utc"),
    }
    official = metrics.get("official")
    split = metrics.get("split")
    scores = {split: official} if split in GOLD_SPLITS and isinstance(official, dict) else None
    return meta, scores


def load_run(path: Path, attributes: tuple[TargetAttribute, ...], is_sample: bool = False) -> Run:
    fused_path = path / "fused.csv"
    if not fused_path.is_file():
        raise InvalidRun(f"{path} has no fused.csv")
    fused = _read_csv(fused_path)
    if "_id" not in fused.columns:
        raise InvalidRun(f"{fused_path} has no _id column")

    if fused["_id"].duplicated().any():
        raise InvalidRun(f"{fused_path} has duplicate _id values")
    engine: EngineThreshold | None = None
    decisions: dict[tuple[str, str], dict] = {}
    if (path / FUSION_DECISIONS).is_file():
        meta, scores = _fusion_meta(path)
        decisions, engine = _read_engine_decisions(path / FUSION_DECISIONS)
        cand_path = path / "candidates.parquet"
        if not cand_path.is_file():
            raise InvalidRun(f"{path} has {FUSION_DECISIONS} but no candidates.parquet")
        cand = _read_parquet(cand_path)
    else:
        meta = _read_json_object(path / "run.json")
        scores = _read_json(path / "scores.json") if (path / "scores.json").is_file() else None
        if scores is not None and not (
            isinstance(scores, dict) and all(isinstance(v, dict) for v in scores.values())
        ):
            raise InvalidRun(f"{path / 'scores.json'} must map each split to an object")
        cand_path = path / "candidates.csv"
        cand = _read_csv(cand_path) if cand_path.is_file() else None
    attr_names = [a.name for a in attributes]

    candidates_by_cell: dict[tuple[str, str], list[Candidate]] = {}
    members: dict[str, dict[str, str]] = {}  # cluster_id -> record_id -> source
    if cand is not None:
        missing = set(CANDIDATE_COLUMNS) - set(cand.columns)
        if missing:
            raise InvalidRun(f"{cand_path} lacks columns {sorted(missing)}")
        has_score = "score" in cand.columns
        # Parquet keeps nulls; an empty string is how CSV runs spell a missing value.
        text = {c: str for c in CANDIDATE_COLUMNS}
        cand = cand.fillna({c: "" for c in CANDIDATE_COLUMNS}).astype(text)
        for row in cand.itertuples(index=False):
            c = Candidate(
                record_id=row.record_id,
                source=row.source,
                value=row.value,
                score=_score(str(row.score)) if has_score else None,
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
            if (cluster_id, attr) in decisions:
                cell = engine_cell(cell, decisions[(cluster_id, attr)])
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
        engine=engine,
    )


class RunRepository:
    """Discovers run folders and caches parsed runs until their files change."""

    def __init__(
        self,
        runs_dir: Path | None,
        sample_dir: Path | None,
        attributes: tuple[TargetAttribute, ...],
        fusion_dir: Path | None = None,
    ):
        self.runs_dir = runs_dir
        self.sample_dir = sample_dir
        self.fusion_dir = fusion_dir
        self.attributes = attributes
        self._cache: dict[str, tuple[tuple, Run]] = {}
        self._lock = threading.Lock()
        self._reported_clashes: set[str] = set()

    def _locations(self) -> dict[str, tuple[Path, bool]]:
        """Run folders by id. Later folders win: real runs override samples, imported runs fusion runs."""
        found: dict[str, tuple[Path, bool]] = {}
        bases = (
            (self.sample_dir, True, RUN_MARKERS),
            (self.fusion_dir, False, FUSION_RUN_MARKERS),
            (self.runs_dir, False, RUN_MARKERS),
        )
        for base, is_sample, markers in bases:
            if base is None or not base.is_dir():
                continue
            for child in sorted(base.iterdir()):
                if not (child.is_dir() and RUN_ID_PATTERN.match(child.name)):
                    continue
                if not all((child / name).is_file() for name in markers):
                    continue
                earlier = found.get(child.name)
                if earlier and not earlier[1] and child.name not in self._reported_clashes:
                    self._reported_clashes.add(child.name)
                    logger.warning("run %s in %s hides the one in %s", child.name, base, earlier[0].parent)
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
