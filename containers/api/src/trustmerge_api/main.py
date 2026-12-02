"""FastAPI application: runs, review queue, reviewer decisions, provenance exports.

Reviewer decisions are stored in the team's review format (see reviews.py).
"""

from __future__ import annotations

import csv
import io
import logging
import time
from collections import Counter
from collections.abc import Callable
from typing import Literal

import pandas as pd
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Security, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .agreement import backing, values_agree
from .auth import ApiKeyMiddleware, api_key_scheme
from .config import MAX_UPLOAD_BYTES, Settings, load_settings
from .extract.routes import ExtractBodyMiddleware, build_extract_router
from .extract.service import Extractor
from .iap import IapMiddleware
from .jobs.routes import (
    build_jobs_router,
    job_http_exception_handler,
    request_invalid_handler,
)
from .models import (
    AttributeCounts,
    CandidateOut,
    CellDetail,
    CellOut,
    CellPage,
    ColumnPreview,
    Counts,
    DecisionIn,
    DecisionOut,
    EntityDetail,
    EntityValue,
    Health,
    Metrics,
    OptionOut,
    RecordCell,
    RecordOut,
    RecordPage,
    RunInfo,
    RunSummary,
    SchemaAttribute,
    SourceColumn,
    SourceCount,
    SourcePreview,
    SplitScores,
)
from .observability import RequestMetrics, add_request_observer, configure_json_logging
from .review import (
    AUTO_ACCEPTED,
    FUSION_DECISION,
    NEEDS_REVIEW,
    UNRESOLVED,
    auto_status,
    evidence_for,
    final_state,
    is_current,
    options_for,
    value_confidence,
)
from .reviews import ReviewLog, ReviewLogFull
from .runs import Cell, InvalidRun, Run, RunNotFound, RunRepository
from .schema import load_target_schema, suggest_mapping

logger = logging.getLogger("trustmerge.api")

ThresholdQuery = Query(default=None, ge=0.0, le=1.0, description="Auto-accept threshold.")


class Services:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.attributes = load_target_schema(settings.schema_path)
        self.runs = RunRepository(
            settings.runs_dir, settings.sample_runs_dir, self.attributes, settings.app_runs_dir
        )
        self.reviews = ReviewLog(settings.reviews_dir, settings.review_log_max_bytes)
        self.metrics = RequestMetrics()

    def run(self, run_id: str) -> Run:
        try:
            return self.runs.get(run_id)
        except RunNotFound:
            raise HTTPException(status_code=404, detail=f"run '{run_id}' not found") from None
        except InvalidRun as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    def threshold(self, value: float | None, run: Run) -> float:
        """The request's threshold, else the run's own (run.json), else the server default."""
        if value is not None:
            return value
        return self.settings.default_threshold if run.threshold is None else run.threshold


def create_app(
    settings: Settings | None = None,
    extractor: Extractor | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    services = Services(settings or load_settings())
    if services.settings.log_format == "json":
        configure_json_logging()
    app = FastAPI(
        title="TrustMerge API",
        version=__version__,
        description="Confidence-aware review of fused company records.",
    )
    # Middleware added first sits closest to the routes. With a key set, the order from the outside is: the
    # request log (so a refused request is logged as a 401), CORS (a preflight is answered before the key
    # check and a refusal carries the CORS headers), the key check, then the routes.
    app.add_middleware(ExtractBodyMiddleware)
    if services.settings.api_key:
        app.add_middleware(
            ApiKeyMiddleware,
            api_key=services.settings.api_key,
            # Health stays open for Cloud Run's checks and the deploy script; so do FastAPI's docs. The paths
            # are read from the app, so they follow it if one of them is moved or turned off.
            open_paths={
                path
                for path in (
                    "/api/health",
                    app.docs_url,
                    app.swagger_ui_oauth2_redirect_url,
                    app.redoc_url,
                    app.openapi_url,
                )
                if path
            },
        )
    if services.settings.iap_audience:
        app.add_middleware(
            IapMiddleware,
            audience=services.settings.iap_audience,
            allowed_emails=services.settings.iap_allowed_emails,
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(services.settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.services = services
    add_request_observer(app, services.metrics, json_logs=services.settings.log_format == "json")
    # Every route but /api/health goes on this router, which declares the X-API-Key header in the OpenAPI
    # document (the key check itself is the middleware above, which needs no such declaration).
    api = APIRouter(dependencies=[Security(api_key_scheme)])

    def get_services() -> Services:
        return services

    # ---------- helpers ----------

    def run_info(run: Run) -> dict:
        return dict(
            run_id=run.run_id,
            method=run.meta.get("method", run.run_id),
            description=run.meta.get("description", ""),
            created_at=run.meta.get("created_at"),
            is_sample=run.is_sample,
            n_entities=len(run.entities),
            n_cells=len(run.cells),
            confidence_source=run.confidence_source,
            threshold=services.threshold(None, run),
            default_threshold=services.threshold(None, run),
            added_source=run.added_source,
            started_from=run.started_from,
        )

    def live_decisions(svc: Services, run: Run) -> dict[str, dict]:
        """Latest decision per cell, dropping decisions made against an older fused value."""
        return {
            cid: d
            for cid, d in svc.reviews.latest(run.run_id).items()
            if cid in run.cells and is_current(run.cells[cid], d)
        }

    def split_scores(run: Run) -> dict[str, SplitScores] | None:
        if run.scores is None:
            return None
        try:
            return {split: SplitScores.model_validate(v) for split, v in run.scores.items()}
        except ValidationError as exc:
            logger.warning("ignoring malformed scores.json in run %s: %s", run.run_id, exc)
            return None

    def entity_name(run: Run, cell: Cell) -> str:
        return next(e.name for e in run.entities if e.entity_key == cell.entity_key)

    def cell_out(run: Run, cell: Cell, threshold: float, decision: dict | None, name: str) -> CellOut:
        options = options_for(cell)
        status, value = final_state(cell, threshold, decision)
        return CellOut(
            cell_id=cell.cell_id,
            entity_key=cell.entity_key,
            cluster_id=cell.cluster_id,
            entity_name=name,
            attribute=cell.attribute,
            fused_value=cell.fused_value,
            confidence=cell.confidence,
            confidence_source=cell.confidence_source,
            support=cell.support,
            n_sources=cell.n_sources,
            auto_status=auto_status(cell, threshold),
            final_status=status,
            final_value=value,
            evidence=evidence_for(cell, options),
            options=[OptionOut(**o.__dict__) for o in options],
            candidates=[CandidateOut(**c.__dict__) for c in cell.candidates],
            decision=DecisionOut(**decision) if decision else None,
        )

    def counts(cells: list[Cell], threshold: float, decisions: dict[str, dict]) -> dict:
        auto = Counter(auto_status(c, threshold) for c in cells)
        reviewed = sum(1 for c in cells if c.cell_id in decisions)
        pending = sum(
            1 for c in cells if auto_status(c, threshold) == NEEDS_REVIEW and c.cell_id not in decisions
        )
        return dict(
            total=len(cells),
            auto_accepted=auto[AUTO_ACCEPTED],
            needs_review=auto[NEEDS_REVIEW],
            unresolved=auto[UNRESOLVED],
            reviewed=reviewed,
            pending_review=pending,
        )

    # ---------- routes ----------

    @app.get("/api/health", response_model=Health, tags=["meta"])
    def health(svc: Services = Depends(get_services)) -> Health:
        return Health(version=__version__, runs=len(svc.runs.list_ids()))

    @api.get("/api/metrics", response_model=Metrics, tags=["meta"])
    def metrics(svc: Services = Depends(get_services)) -> Metrics:
        """Requests, latency and reviewer decisions since this process started."""
        return Metrics(**svc.metrics.snapshot())

    @api.get("/api/schema", response_model=list[SchemaAttribute], tags=["meta"])
    def schema(svc: Services = Depends(get_services)) -> list[SchemaAttribute]:
        return [SchemaAttribute(**a.__dict__) for a in svc.attributes]

    @api.post("/api/sources/preview", response_model=SourcePreview, tags=["sources"])
    async def preview_source(
        file: UploadFile = File(...), svc: Services = Depends(get_services)
    ) -> SourcePreview:
        """Profile an uploaded CSV and suggest how its columns map to the target schema."""
        raw = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="file larger than 25 MB")
        try:
            header = next(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace")), strict=True))
        except (StopIteration, csv.Error):
            header = []
        if len(header) > svc.settings.max_columns:
            raise HTTPException(
                status_code=413,
                detail=f"file has more than {svc.settings.max_columns} columns",
            )
        try:
            df = pd.read_csv(
                io.BytesIO(raw),
                dtype=str,
                keep_default_na=False,
                encoding_errors="replace",
                index_col=False,
                nrows=svc.settings.max_rows + 1,
            )
        except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"could not parse CSV: {exc}") from None
        if len(df) > svc.settings.max_rows:
            raise HTTPException(status_code=413, detail=f"file has more than {svc.settings.max_rows:,} rows")
        mapping = suggest_mapping(list(df.columns), svc.attributes)
        columns = []
        for col in df.columns:
            values = [v for v in df[col].tolist() if v.strip()]
            attr, score = mapping[col]
            columns.append(
                ColumnPreview(
                    name=col,
                    non_empty=len(values),
                    sample_values=values[:3],
                    suggested_attribute=attr,
                    score=score,
                )
            )
        mapped = {c.suggested_attribute for c in columns}
        unmapped = [a.name for a in svc.attributes if a.required and a.name not in mapped]
        return SourcePreview(
            filename=file.filename or "upload.csv",
            n_rows=len(df),
            n_columns=len(df.columns),
            columns=columns,
            unmapped_required=unmapped,
        )

    @api.get("/api/runs", response_model=list[RunInfo], tags=["runs"])
    def list_runs(svc: Services = Depends(get_services)) -> list[RunInfo]:
        infos = []
        for run_id in svc.runs.list_ids():
            try:
                infos.append(RunInfo(**run_info(svc.runs.get(run_id))))
            except InvalidRun as exc:
                logger.warning("skipping invalid run %s: %s", run_id, exc)
        return infos

    @api.get("/api/runs/{run_id}", response_model=RunSummary, tags=["runs"])
    def run_summary(
        run_id: str, threshold: float | None = ThresholdQuery, svc: Services = Depends(get_services)
    ) -> RunSummary:
        run = svc.run(run_id)
        t = svc.threshold(threshold, run)
        decisions = live_decisions(svc, run)
        cells = list(run.cells.values())
        per_attr = [
            AttributeCounts(attribute=a, **counts([c for c in cells if c.attribute == a], t, decisions))
            for a in run.attributes
        ]
        return RunSummary(
            **{**run_info(run), "threshold": t},
            attributes=run.attributes,
            sources=[
                SourceCount(
                    name=s,
                    n_records=n,
                    columns=[SourceColumn(name=c, attribute=a) for c, a in run.added_source_columns]
                    if s == run.added_source and run.added_source_columns is not None
                    else None,
                )
                for s, n in run.source_counts.items()
            ],
            counts=Counts(**counts(cells, t, decisions)),
            per_attribute=per_attr,
            scores=split_scores(run),
        )

    @api.get("/api/runs/{run_id}/cells", response_model=CellPage, tags=["review"])
    def list_cells(
        run_id: str,
        threshold: float | None = ThresholdQuery,
        status: Literal["needs_review", "auto_accepted", "unresolved", "all"] = "needs_review",
        reviewed: bool | None = Query(default=None, description="Filter on having a reviewer decision."),
        attribute: str | None = None,
        q: str | None = Query(default=None, description="Case-insensitive search in the entity name."),
        sort: Literal["confidence", "entity"] = "confidence",
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=500),
        svc: Services = Depends(get_services),
    ) -> CellPage:
        """The review queue. By default: cells below the threshold, least confident first."""
        run = svc.run(run_id)
        t = svc.threshold(threshold, run)
        decisions = live_decisions(svc, run)
        needle = (q or "").casefold().strip()
        rows = []
        for entity in run.entities:
            if needle and needle not in entity.name.casefold():
                continue
            for attr, cell in entity.cells.items():
                if attribute and attr != attribute:
                    continue
                if status != "all" and auto_status(cell, t) != status:
                    continue
                if reviewed is not None and (cell.cell_id in decisions) != reviewed:
                    continue
                rows.append((entity.name, cell))
        if sort == "confidence":
            rows.sort(key=lambda r: (r[1].confidence if r[1].confidence is not None else -1.0, r[0]))
        else:
            rows.sort(key=lambda r: (r[0].casefold(), run.attributes.index(r[1].attribute)))
        page = rows[offset : offset + limit]
        return CellPage(
            total=len(rows),
            offset=offset,
            limit=limit,
            items=[cell_out(run, c, t, decisions.get(c.cell_id), name) for name, c in page],
        )

    @api.get("/api/runs/{run_id}/cells/{cell_id}", response_model=CellDetail, tags=["review"])
    def get_cell(
        run_id: str,
        cell_id: str,
        threshold: float | None = ThresholdQuery,
        svc: Services = Depends(get_services),
    ) -> CellDetail:
        run = svc.run(run_id)
        cell = run.cells.get(cell_id)
        if cell is None:
            raise HTTPException(status_code=404, detail=f"cell '{cell_id}' not found")
        t = svc.threshold(threshold, run)
        history = [d for d in svc.reviews.all(run_id) if d["cell_id"] == cell_id]
        current = history[-1] if history and is_current(cell, history[-1]) else None
        base = cell_out(run, cell, t, current, entity_name(run, cell))
        # Match individual candidates, as the CSV export does. An option group's
        # representative need not share every member's relation to a reviewer edit.
        credited = backing(cell.attribute, [c.compared for c in cell.candidates], base.final_value)
        final_sources = sorted(
            {c.source or c.record_id for c, ok in zip(cell.candidates, credited, strict=True) if ok}
        )
        return CellDetail(
            **base.model_dump(),
            final_sources=final_sources,
            history=[DecisionOut(**d) for d in history],
        )

    @api.post("/api/runs/{run_id}/decisions", response_model=DecisionOut, status_code=201, tags=["review"])
    def record_decision(run_id: str, body: DecisionIn, svc: Services = Depends(get_services)) -> DecisionOut:
        run = svc.run(run_id)
        cell = run.cells.get(body.cell_id)
        if cell is None:
            raise HTTPException(status_code=404, detail=f"cell '{body.cell_id}' not found")
        value = (body.value or "").strip() or None
        if body.action == "accept":
            value = value or cell.fused_value or None
            if value is None:
                raise HTTPException(
                    status_code=422, detail="nothing to accept: choose a source value or use edit"
                )
            from_source = values_agree(cell.attribute, value, cell.fused_value) or any(
                values_agree(cell.attribute, c.compared, value) for c in cell.candidates
            )
            if not from_source:
                # A source's own label (not the value fusion compared) is no accept value: the options
                # show the compared values, and an ambiguous label is not a valid value for the attribute.
                own_label = any(values_agree(cell.attribute, c.value, value) for c in cell.candidates)
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "that is a source's own label, which maps to another value; "
                        "accept the mapped value or use edit"
                        if own_label
                        else "accept takes the fused value or a source value; use edit for a new value"
                    ),
                )
        if body.action == "unresolved":
            value = None
        try:
            record = svc.reviews.append(
                run_id,
                cluster_id=cell.cluster_id,
                attribute=cell.attribute,
                action=body.action,
                final_value=value,
                fusion_chosen_value=cell.fused_value or None,
                fusion_decision=FUSION_DECISION[auto_status(cell, svc.threshold(None, run))],
                reviewer=body.reviewer,
                comment=body.note,
            )
        except ReviewLogFull:
            raise HTTPException(
                status_code=507,
                detail=f"the review log of run '{run_id}' is full on this server; no more decisions are kept",
            ) from None
        svc.metrics.decision_recorded(body.action)
        return DecisionOut(**record)

    @api.get("/api/runs/{run_id}/decisions", response_model=list[DecisionOut], tags=["review"])
    def list_decisions(run_id: str, svc: Services = Depends(get_services)) -> list[DecisionOut]:
        svc.run(run_id)
        return [DecisionOut(**d) for d in svc.reviews.all(run_id)]

    @api.get("/api/runs/{run_id}/records", response_model=RecordPage, tags=["records"])
    def list_records(
        run_id: str,
        threshold: float | None = ThresholdQuery,
        q: str | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=500),
        svc: Services = Depends(get_services),
    ) -> RecordPage:
        """Consolidated records, one per entity, with the status of every value."""
        run = svc.run(run_id)
        t = svc.threshold(threshold, run)
        decisions = live_decisions(svc, run)
        needle = (q or "").casefold().strip()
        entities = [e for e in run.entities if not needle or needle in e.name.casefold()]
        items = []
        for entity in entities[offset : offset + limit]:
            cells = {}
            for attr, cell in entity.cells.items():
                status, value = final_state(cell, t, decisions.get(cell.cell_id))
                cells[attr] = RecordCell(
                    cell_id=cell.cell_id,
                    value=value,
                    status=status,
                    confidence=value_confidence(cell, status, value),
                )
            items.append(
                RecordOut(
                    entity_key=entity.entity_key,
                    cluster_id=entity.cluster_id,
                    name=entity.name,
                    sources=entity.sources,
                    cells=cells,
                )
            )
        return RecordPage(total=len(entities), offset=offset, limit=limit, items=items)

    @api.get(
        "/api/runs/{run_id}/entity",
        response_model=EntityDetail,
        tags=["records"],
        responses={404: {"description": "The run or record was not found."}},
    )
    def get_entity(
        run_id: str,
        record_id: str = Query(min_length=1, max_length=300, description="A source record id."),
        threshold: float | None = ThresholdQuery,
        svc: Services = Depends(get_services),
    ) -> EntityDetail:
        """Return the entity that contains one source record."""
        run = svc.run(run_id)
        entity = next((item for item in run.entities if record_id in item.record_ids), None)
        if entity is None:
            raise HTTPException(status_code=404, detail=f"no record '{record_id}' in run '{run_id}'")
        t = svc.threshold(threshold, run)
        decisions = live_decisions(svc, run)
        values = []
        for attribute in run.attributes:
            cell = entity.cells[attribute]
            status, value = final_state(cell, t, decisions.get(cell.cell_id))
            options = options_for(cell)
            values.append(
                EntityValue(
                    attribute=attribute,
                    cell_id=cell.cell_id,
                    value=value,
                    status=status,
                    confidence=value_confidence(cell, status, value),
                    confidence_source=cell.confidence_source,
                    support=cell.support,
                    n_sources=cell.n_sources,
                    conflict=len(options) >= 2,
                    candidates=[CandidateOut(**candidate.__dict__) for candidate in cell.candidates],
                )
            )
        return EntityDetail(
            run_id=run_id,
            record_id=record_id,
            entity_key=entity.entity_key,
            cluster_id=entity.cluster_id,
            name=entity.name,
            sources=entity.sources,
            record_ids=entity.record_ids,
            threshold=t,
            values=values,
        )

    @api.get("/api/runs/{run_id}/export.csv", tags=["export"], response_class=Response)
    def export(
        run_id: str, threshold: float | None = ThresholdQuery, svc: Services = Depends(get_services)
    ) -> Response:
        from .export import export_csv

        run = svc.run(run_id)
        body = export_csv(run, svc.threshold(threshold, run), live_decisions(svc, run))
        return Response(
            content=body,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{run_id}_consolidated.csv"'},
        )

    # HEAD for link checkers; hidden so the OpenAPI spec keeps one operation per path.
    api.add_api_route("/api/runs/{run_id}/export.csv", export, methods=["HEAD"], include_in_schema=False)

    @api.get("/api/runs/{run_id}/decisions.jsonl", tags=["export"], response_class=PlainTextResponse)
    def export_decisions(run_id: str, svc: Services = Depends(get_services)) -> PlainTextResponse:
        svc.run(run_id)
        return PlainTextResponse(
            svc.reviews.raw(run_id),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{run_id}_reviews.jsonl"'},
        )

    app.include_router(api)
    app.include_router(build_extract_router(services.settings, extractor, clock))
    if services.settings.cloud_project:
        if not (
            services.settings.jobs_enabled
            and services.settings.iap_audience
            and services.settings.iap_allowed_emails
        ):
            raise ValueError("Cloud job submission requires jobs to be enabled and IAP accounts configured")
        from .jobs.cloud_routes import build_cloud_jobs_router

        # The protected, on-demand jobs service: Firestore + Storage + Cloud Run, IAP required.
        app.include_router(build_cloud_jobs_router(services.settings))
    else:
        # The local/public Redis/RQ backend, unchanged.
        app.include_router(build_jobs_router(services.settings))
    app.add_exception_handler(RequestValidationError, request_invalid_handler)
    app.add_exception_handler(StarletteHTTPException, job_http_exception_handler)
    return app


app = create_app()
