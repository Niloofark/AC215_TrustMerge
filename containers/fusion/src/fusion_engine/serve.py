"""Prediction service (MS3): the calibrated confidence model behind a small HTTP API (`fusion-serve`).

    GET  /health    the service is up, and which model version it loaded
    POST /predict   one company field with its candidate values -> the chosen value, its confidence, accept or
                    review, and each candidate's score (the same code as `fusion-run --method calibrated`)
    GET  /metrics   requests, decisions and p50/p95 latency counted since this instance started
    GET  /docs      interactive OpenAPI documentation (FastAPI)

The model folder comes from fusion-train (model.joblib, model.json, tuned_rules.json, schema/). On Cloud Run it is
mounted read-only from gs://trustmerge-models. Settings (environment):

    TM_MODEL_DIR    model folder (default /models/current)
    TM_TOLERANCE    0.01, 0.02 or 0.05: which frozen threshold decides (default: the model's, 0.05)
    TM_LOG_FORMAT   json: one JSON object per log line on stdout, which Cloud Logging parses (set on Cloud Run)
    TM_ALLOW_NO_SCHEMA  1: serve a model folder without schema/ (every value then counts as valid, unlike in
                    training); otherwise such a folder is refused at startup
    PORT            port to listen on (Cloud Run sets it; default 8080)

Each request writes one log line with route, status, latency_ms, model_version and, for /predict, the decision.
Candidate values are not logged.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, Field

from . import __version__
from .baseline import fuse_one, group_candidates, load_choices
from .calibrated import apply_scores, score_candidates
from .config import ATTRIBUTES, TOLERANCES
from .decision import decide
from .features import SchemaChecks
from .industry import map_industry_candidates
from .model import load

log = logging.getLogger("trustmerge.fusion.serve")
DEFAULT_MODEL_DIR = "/models/current"
LATENCY_WINDOW = 1000
Attribute = Literal["name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"]
if (
    list(Attribute.__args__) != ATTRIBUTES
):  # an explicit check, not an assert: it must hold under python -O too
    raise RuntimeError(f"serve.Attribute {Attribute.__args__} differs from config.ATTRIBUTES {ATTRIBUTES}")


# ---------------------------------------------------------------- request and response shapes


class CandidateIn(BaseModel):
    value: str = Field(min_length=1, max_length=2000, description="the value as the source gives it")
    source: str = Field(min_length=1, max_length=64, description="forbes, dbpedia or fullcontact")
    record_id: str | None = Field(
        None,
        max_length=512,
        description="the source record; default req_<n>_<source>, which no given ID uses",
    )
    match_probability: float | None = Field(None, ge=0, le=1, description="from matching, if known")


class PredictIn(BaseModel):
    attribute: Attribute
    candidates: list[CandidateIn] = Field(min_length=1, max_length=50)

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "attribute": "city",
                    "candidates": [
                        {"value": "Wolfsburg", "source": "forbes"},
                        {"value": "Wolfsburg", "source": "dbpedia"},
                        {"value": "Berlin", "source": "fullcontact"},
                    ],
                }
            ]
        }
    }


class CandidateOut(BaseModel):
    value: str
    source: str
    record_id: str
    score: float = Field(description="P(this candidate is correct), calibrated")


class PredictOut(BaseModel):
    attribute: str
    value: str | None = Field(description="the value the tuned rules chose; null when no candidate is usable")
    confidence: float | None = Field(description="calibrated probability that the chosen value is correct")
    decision: Literal["accept", "review", "unresolved"]
    threshold: float | None = Field(
        description="frozen on validation for the tolerance; null: accept nothing"
    )
    tolerance: float
    reason: str
    model_version: str
    candidates: list[CandidateOut]


class Health(BaseModel):
    status: Literal["ok"]
    model_version: str
    tolerance: float
    threshold: float | None
    schema_: bool = Field(alias="schema", description="the value checks (schema/) are loaded")
    fusion_engine: str

    model_config = {"populate_by_name": True}


# ---------------------------------------------------------------- the predictor


class Predictor:
    """Model folder loaded once; predict() fuses one field exactly as fusion-run --method calibrated does."""

    def __init__(self, model_dir: str | Path, tolerance: float | None = None, allow_no_schema: bool = False):
        model_dir = Path(model_dir)
        self.model, self.meta = load(model_dir)
        self.choices, _ = load_choices(model_dir / "tuned_rules.json")
        schema = model_dir / "schema"
        self.has_schema = schema.is_dir()
        if not self.has_schema:
            # Training scored values with these checks; without them every value counts as valid, a silent skew
            if not allow_no_schema:
                raise FileNotFoundError(
                    f"{schema} not found: train the model with fusion-train --bench <MaDI-Bench> "
                    "(set TM_ALLOW_NO_SCHEMA=1 to serve it anyway, every value counting as valid)"
                )
            log.warning("no schema/ in %s: every value counts as valid (TM_ALLOW_NO_SCHEMA)", model_dir)
        self.checks = SchemaChecks.from_folder(schema) if self.has_schema else None
        self.taxonomy = schema / "GICS_Industry_Taxonomy.csv" if self.has_schema else None
        self.tolerance = float(tolerance if tolerance is not None else self.meta.get("tolerance", 0.05))
        if self.tolerance not in TOLERANCES:
            raise ValueError(f"tolerance must be one of {TOLERANCES}")
        self.threshold = (self.meta.get("thresholds") or {}).get(str(self.tolerance))
        self.version = self.meta.get("model_version", "unknown")

    def predict(self, req: PredictIn) -> PredictOut:
        rows = [
            {
                "cluster_id": "request",
                "attribute": req.attribute,
                "source": c.source.strip().lower(),
                "record_id": c.record_id or f"req_{i}_{c.source.strip().lower()}",
                "value": c.value.strip(),
                "source_date": None,
                "match_probability": c.match_probability,
            }
            for i, c in enumerate(req.candidates)
        ]
        cands = map_industry_candidates(pd.DataFrame(rows), self.taxonomy, "flagged")
        membership = cands[["record_id", "source", "cluster_id"]].drop_duplicates("record_id")
        cands["score"] = score_candidates(cands, membership, self.model, self.checks)
        key = ("request", req.attribute)
        decision = fuse_one(
            "serve",
            "request",
            req.attribute,
            group_candidates(cands)[key],
            self.choices[req.attribute],
            self.threshold,
            self.tolerance,
        )
        apply_scores({key: decision}, cands, self.version)
        decision.decision = decide(decision.confidence, decision.chosen_value, self.threshold)
        return PredictOut(
            attribute=req.attribute,
            value=decision.chosen_value,
            confidence=decision.confidence,
            decision=decision.decision,
            threshold=self.threshold,
            tolerance=self.tolerance,
            reason=decision.reason,
            model_version=self.version,
            candidates=[
                CandidateOut(value=r.raw_value, source=r.source, record_id=r.record_id, score=float(r.score))
                for r in cands.itertuples(index=False)
            ],
        )


# ---------------------------------------------------------------- monitoring


class Metrics:
    """What this instance served since it started (Cloud Run's own charts cover all instances)."""

    def __init__(self, window: int = LATENCY_WINDOW):
        self.lock = threading.Lock()
        self.started = datetime.now(UTC)
        self.requests: Counter[str] = Counter()
        self.errors = 0
        self.decisions: Counter[str] = Counter()
        self.latencies: deque[float] = deque(maxlen=window)

    def observe(self, route: str, status: int, latency_ms: float, decision: str | None) -> None:
        with self.lock:
            self.requests[route] += 1
            self.errors += int(status >= 500)
            if decision:
                self.decisions[decision] += 1
            if route == "/predict":
                self.latencies.append(latency_ms)

    def snapshot(self, model_version: str) -> dict[str, object]:
        with self.lock:
            lat = sorted(self.latencies)
            total = sum(self.decisions.values())
            return {
                "model_version": model_version,
                "started": self.started.isoformat(timespec="seconds"),
                "requests": dict(self.requests),
                "server_errors": self.errors,
                "predictions": total,
                "decisions": dict(self.decisions),
                "decision_shares": {k: round(v / total, 4) for k, v in self.decisions.items()}
                if total
                else {},
                "predict_latency_ms": {
                    "p50": _percentile(lat, 0.50),
                    "p95": _percentile(lat, 0.95),
                    "window": len(lat),
                },
            }


def _percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    return round(sorted_values[min(len(sorted_values) - 1, math.ceil(q * len(sorted_values)) - 1)], 2)


class JsonFormatter(logging.Formatter):
    """One JSON object per line, the shape Cloud Logging reads from stdout (same keys as the API container)."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "logger": record.name,
        }
        if record.exc_info:
            entry["message"] += "\n" + self.formatException(record.exc_info)
        for key, value in getattr(record, "fields", {}).items():
            entry.setdefault(key, value)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(json_logs: bool) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter() if json_logs else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


# ---------------------------------------------------------------- the app


def create_app(
    model_dir: str | Path | None = None, tolerance: float | None = None, allow_no_schema: bool | None = None
) -> FastAPI:
    model_dir = model_dir or os.environ.get("TM_MODEL_DIR", DEFAULT_MODEL_DIR)
    if tolerance is None and os.environ.get("TM_TOLERANCE"):
        tolerance = float(os.environ["TM_TOLERANCE"])
    if allow_no_schema is None:
        allow_no_schema = os.environ.get("TM_ALLOW_NO_SCHEMA") == "1"
    predictor = Predictor(model_dir, tolerance, allow_no_schema)
    metrics = Metrics()
    app = FastAPI(
        title="TrustMerge prediction service",
        version=__version__,
        description="Calibrated confidence for fused company values (MS3). See fusion_engine/serve.py.",
    )
    log.info(
        "model %s loaded from %s (tolerance %s, threshold %s)",
        predictor.version,
        model_dir,
        predictor.tolerance,
        predictor.threshold,
    )

    @app.middleware("http")
    async def observe(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        start = time.perf_counter()
        status, decision = 500, None
        try:
            response = await call_next(request)
            status = response.status_code
            decision = getattr(request.state, "decision", None)
            return response
        finally:
            latency = round((time.perf_counter() - start) * 1000, 2)
            # The route template, so paths nobody serves (scanners, typos) share one bucket instead of each
            # adding a key to /metrics for as long as the instance runs
            route = getattr(request.scope.get("route"), "path", None) or "unmatched"
            metrics.observe(route, status, latency, decision)
            fields = {
                "route": route,
                "path": request.url.path,
                "method": request.method,
                "status": status,
                "latency_ms": latency,
                "model_version": predictor.version,
            }
            if decision:
                fields.update(decision=decision, attribute=getattr(request.state, "attribute", None))
            log.log(
                logging.ERROR if status >= 500 else logging.INFO,
                "%s %s %s %.1f ms",
                request.method,
                route,
                status,
                latency,
                extra={"fields": fields},
            )

    @app.get("/health", response_model=Health, response_model_by_alias=True, tags=["meta"])
    def health() -> Health:
        return Health(
            status="ok",
            model_version=predictor.version,
            tolerance=predictor.tolerance,
            threshold=predictor.threshold,
            schema=predictor.has_schema,
            fusion_engine=__version__,
        )

    @app.post("/predict", response_model=PredictOut, tags=["predict"])
    def predict(body: PredictIn, request: Request) -> PredictOut:
        out = predictor.predict(body)
        request.state.decision, request.state.attribute = out.decision, out.attribute
        return out

    @app.get("/metrics", tags=["meta"])
    def get_metrics() -> dict[str, object]:
        return metrics.snapshot(predictor.version)

    return app


def cli() -> None:
    """Console entry point (`fusion-serve`): listens on $PORT (default 8080)."""
    import uvicorn

    json_logs = os.environ.get("TM_LOG_FORMAT", "").lower() == "json"
    configure_logging(json_logs)
    uvicorn.run(
        create_app(),
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        access_log=not json_logs,
        log_config=None,
    )
