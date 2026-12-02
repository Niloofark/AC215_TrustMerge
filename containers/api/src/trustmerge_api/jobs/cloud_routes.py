"""The public web service serves jobs from the on-demand cloud backend, owned per browser."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

import requests
from fastapi import APIRouter, File, Form, Query, Request, Security, UploadFile
from fastapi.responses import JSONResponse, Response
from google.api_core.exceptions import Aborted, GoogleAPICallError, RetryError
from google.auth.exceptions import GoogleAuthError

from ..auth import api_key_scheme
from ..config import MAX_UPLOAD_BYTES, Settings
from ..extract.models import EXTRACT_MAX_CHARS
from .browser import check_browser_origin, ensure_browser_session, require_browser_subject, session_subject
from .cloud import CloudError, CloudHandles, CloudJobStore, run_in_cloud, submission_digest
from .models import (
    IDEMPOTENCY_KEY,
    Capabilities,
    ExtractAvailability,
    FusionMethod,
    FusionMethods,
    JobPage,
    JobSpec,
    JobState,
    JobStatus,
    MatchingMethod,
    MatchingMethods,
    MethodAvailability,
    SingleEntry,
    SingleJobRequest,
)
from .routes import (
    IdempotencyKeyHeader,
    JobIdPath,
    _clean_filename,
    _errors,
    _refuse,
    _spec_json,
    _status_response,
)
from .validate import (
    JobRefusal,
    check_combination,
    check_ids,
    check_jev_rows,
    check_mappings,
    check_source_name,
    parse_spec,
    read_csv,
    single_input,
)

CLOUD_ERRORS = {
    "dispatch_pending": (
        503,
        "queue_unavailable",
        "Launch is unconfirmed. Retry the same submission after the launch check (up to 12 minutes).",
    ),
    "demo_closed": (503, "demo_closed", "The demo window has ended; no new jobs are accepted."),
    "quota_exceeded": (503, "quota_exceeded", "The demo execution quota is reached; try again later."),
    "storage_failed": (
        503,
        "storage_unavailable",
        "The job inputs could not be stored; send the same request again.",
    ),
    "transient": (503, "queue_unavailable", "The job backend is not reachable; send the same request again."),
    "idempotency_conflict": (
        409,
        "idempotency_conflict",
        "This Idempotency-Key was already used for a different request.",
    ),
    "job_not_found": (404, "job_not_found", "No job has this id."),
}


def _check_cloud_methods(
    settings: Settings, matching: MatchingMethod, fusion: FusionMethod, n_rows: int
) -> None:
    check_combination(matching, fusion)
    if fusion == "calibrated":
        raise JobRefusal(
            503, "method_unavailable", "The calibrated model is unavailable on the cloud worker."
        )
    if "jev" in (matching, fusion):
        if not settings.cloud_jev_enabled:
            raise JobRefusal(503, "method_unavailable", "Jev is off on the cloud worker.")
        check_jev_rows(n_rows, settings.jev_max_rows)


def _cloud_refuse(code: str) -> JSONResponse:
    status, api_code, message = CLOUD_ERRORS[code]
    return _refuse(status, api_code, message)


class CloudJobService:
    """The routes' cloud path: validation plus the Firestore/Storage/Run dispatch backend."""

    def __init__(self, settings: Settings, handles: CloudHandles):
        self.settings = settings
        self.handles = handles
        self._store: CloudJobStore | None = None

    @property
    def store(self) -> CloudJobStore:
        if self._store is None:
            self._store = CloudJobStore(self.settings, self.handles)
        return self._store

    def gate_key(self, key: str | None) -> str:
        """Cloud jobs need the same Idempotency-Key header; malformed is a 400."""
        if not (key and re.fullmatch(IDEMPOTENCY_KEY, key)):
            raise JobRefusal(
                400, "idempotency_key_required", "Send an Idempotency-Key header (8 to 128 characters)."
            )
        return key

    def capabilities(self) -> Capabilities:
        try:
            usage = self.store.usage()
            reachable = True
        except _TRANSIENT:
            usage, reachable = {}, False
        reason = None
        if not self.store.demo_open():
            reason = "The demo window has ended."
        elif not reachable:
            reason = "The job store is not reachable."
        elif max(usage.get("reserved", 0), usage.get("dispatches", 0)) >= self.settings.cloud_max_executions:
            reason = "The demo has used its execution budget."
        available = reason is None
        base = MethodAvailability(available=available, reason=reason)
        jev = (
            base
            if self.settings.cloud_jev_enabled
            else MethodAvailability(available=False, reason="Jev is off on the cloud worker.")
        )
        calibrated = MethodAvailability(
            available=False, reason="The calibrated model is unavailable on the cloud worker."
        )
        return Capabilities(
            jobs_enabled=run_in_cloud(self.settings),
            queue_reachable=reachable,
            workers=0,  # Cloud Run starts a worker on demand.
            jobs_available=available,
            browser_jobs=True,
            jev_demo=True if self.settings.cloud_jev_enabled else None,
            max_upload_bytes=MAX_UPLOAD_BYTES,
            max_rows=self.settings.max_rows,
            max_columns=self.settings.max_columns,
            chunk_rows=None,
            jev_max_rows=self.settings.jev_max_rows,
            matching=MatchingMethods(splink=base, jev=jev),
            fusion=FusionMethods(tuned=base, calibrated=calibrated, jev=jev),
            extract=ExtractAvailability(
                available=False,
                reason="Text extraction is off for cloud jobs.",
                model=None,
                max_chars=EXTRACT_MAX_CHARS,
            ),
        )

    def accept(
        self,
        *,
        request: Request,
        subject: str,
        key: str,
        job_id: str,
        spec: dict[str, Any],
        csv_bytes: bytes,
        built_in_demo: bool = False,
    ) -> JSONResponse:
        if not built_in_demo and "jev" in (spec["matching_method"], spec["fusion_method"]):
            spec = {**spec, "benchmark": "configured"}
        status, created = self.store.create_job(
            subject=subject, key=key, job_id=job_id, spec=spec, csv_bytes=csv_bytes
        )
        response = JSONResponse(status_code=201 if created else 200, content=status.model_dump(mode="json"))
        ensure_browser_session(request, response)
        return response


def build_cloud_jobs_router(settings: Settings, handles: CloudHandles) -> APIRouter:
    router = APIRouter(dependencies=[Security(api_key_scheme)], tags=["jobs"])
    jobs = CloudJobService(settings, handles)

    @router.post(
        "/api/jobs/batch",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 403, 404, 409, 413, 422, 503),
    )
    def create_batch_job(
        request: Request,
        file: UploadFile = File(..., description="The CSV."),
        spec: str = Form(..., description="A JobSpec as JSON text: source name, column mapping, methods."),
        idempotency_key: str | None = IdempotencyKeyHeader,
    ) -> Response:
        def work() -> Response:
            check_browser_origin(request, settings)
            subject = require_browser_subject(request)
            key = jobs.gate_key(idempotency_key)
            raw = file.file.read(MAX_UPLOAD_BYTES + 1)
            if len(raw) > MAX_UPLOAD_BYTES:
                raise JobRefusal(413, "file_too_large", "The file is larger than 25 MB.")
            frame = read_csv(raw, settings.max_rows, settings.max_columns)
            job_spec = parse_spec(spec)
            check_mappings(job_spec.mappings, list(frame.columns))
            id_column = next(m.source_column for m in job_spec.mappings if m.target_column == "id")
            check_ids(frame, id_column, job_spec.source_name)
            check_source_name(job_spec.source_name, settings.baseline_sources)
            _check_cloud_methods(settings, job_spec.matching_method, job_spec.fusion_method, len(frame))
            return jobs.accept(
                request=request,
                subject=subject,
                key=key,
                job_id=submission_digest(subject, key)[:16],
                spec=_spec_json(
                    job_spec,
                    input_kind="batch",
                    filename=_clean_filename(file.filename),
                    n_rows=len(frame),
                    n_columns=len(frame.columns),
                ),
                csv_bytes=raw,
            )

        return _answer_cloud(work)

    @router.post(
        "/api/jobs/single",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 403, 409, 422, 503),
    )
    def create_single_job(
        request: Request, body: SingleJobRequest, idempotency_key: str | None = IdempotencyKeyHeader
    ) -> Response:
        def work() -> Response:
            check_browser_origin(request, settings)
            subject = require_browser_subject(request)
            key = jobs.gate_key(idempotency_key)
            job_id = submission_digest(subject, key)[:16]
            entry = single_input(body, job_id)
            check_source_name(body.source_name, settings.baseline_sources)
            _check_cloud_methods(settings, body.matching_method, body.fusion_method, 1)
            job_spec = JobSpec(
                source_name=body.source_name,
                mappings=entry.mappings,
                matching_method=body.matching_method,
                fusion_method=body.fusion_method,
            )
            return jobs.accept(
                request=request,
                subject=subject,
                key=key,
                job_id=job_id,
                spec=_spec_json(
                    job_spec, input_kind="single", filename=None, n_rows=1, n_columns=entry.n_columns
                ),
                csv_bytes=entry.csv_bytes,
            )

        return _answer_cloud(work)

    @router.post(
        "/api/jobs/demo/jev",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 403, 404, 409, 503),
    )
    def create_jev_demo(request: Request, idempotency_key: str | None = IdempotencyKeyHeader) -> Response:
        def work() -> Response:
            check_browser_origin(request, settings)
            subject = require_browser_subject(request)
            key = jobs.gate_key(idempotency_key)
            if not settings.cloud_jev_enabled:
                raise JobRefusal(503, "method_unavailable", "The Jev demo is off.")
            job_id = submission_digest(subject, key)[:16]
            # Keep this company aligned with the Jev demo upload fixture and the worker.
            body = SingleJobRequest(
                source_name="jev_demo",
                entry=SingleEntry(id="demo", name="Astral Orchard Demo 001", country="Canada"),
                matching_method="jev",
                fusion_method="jev",
            )
            entry = single_input(body, job_id)
            spec = JobSpec(
                source_name=body.source_name,
                mappings=entry.mappings,
                matching_method=body.matching_method,
                fusion_method=body.fusion_method,
            )
            return jobs.accept(
                request=request,
                subject=subject,
                key=key,
                job_id=job_id,
                spec=_spec_json(
                    spec, input_kind="single", filename=None, n_rows=1, n_columns=entry.n_columns
                ),
                csv_bytes=entry.csv_bytes,
                built_in_demo=True,
            )

        return _answer_cloud(work)

    @router.get("/api/jobs", response_model=JobPage, responses=_errors(401, 403, 422, 503))
    def list_jobs(
        request: Request,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        state: JobState | None = Query(default=None, description="Only jobs in this state."),
    ) -> Response:
        def work() -> Response:
            subject = session_subject(request)
            page = jobs.store.page(limit, offset, state, subject) if subject else JobPage(items=[], total=0)
            return JSONResponse(content=page.model_dump(mode="json"))

        return _answer_cloud(work)

    @router.get("/api/jobs/{job_id}", response_model=JobStatus, responses=_errors(401, 403, 404, 422, 503))
    def get_job(request: Request, job_id: JobIdPath) -> Response:
        def work() -> Response:
            subject = session_subject(request)
            status = jobs.store.status(job_id, subject) if subject else None
            if status is None:
                raise JobRefusal(404, "job_not_found", "No job has this id.")
            return _status_response(status, 200)

        return _answer_cloud(work)

    @router.get("/api/capabilities", response_model=Capabilities)
    def capabilities(request: Request, response: Response) -> Capabilities:
        # Same-origin fetches can start a session. A cross-site navigation to this URL cannot replace it.
        if not session_subject(request) and request.headers.get("sec-fetch-site") in (
            None,
            "same-origin",
            "none",
        ):
            ensure_browser_session(request, response)
        return jobs.capabilities()

    return router


# Client failures that mean "the backend is unreachable" rather than "the request was wrong": they all answer
# the same transient 503, so the client can send the same request again.
_TRANSIENT = (
    GoogleAPICallError,
    RetryError,
    GoogleAuthError,
    requests.ConnectionError,
    requests.Timeout,
)


def _answer_cloud(work: Callable[[], Response]) -> Response:
    """Run a cloud route's work; a refusal or a backend error becomes the matching error answer."""
    try:
        return work()
    except JobRefusal as refusal:
        return _refuse(refusal.status, refusal.code, refusal.message, refusal.errors)
    except _TRANSIENT:
        return _cloud_refuse("transient")
    except ValueError as exc:
        # The Firestore SDK chains its last Aborted error after exhausting transaction retries.
        if not isinstance(exc.__cause__, Aborted):
            raise
        logging.getLogger("trustmerge.api").warning("Cloud job transaction exhausted its retries")
        return _cloud_refuse("transient")
    except CloudError as exc:
        status, api_code, message = CLOUD_ERRORS.get(
            exc.args[0], (503, "queue_unavailable", "The job backend failed.")
        )
        return _refuse(status, api_code, message)
