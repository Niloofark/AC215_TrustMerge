"""The job routes: stubs (503 `jobs_disabled` when off, else 501), and a real GET /api/capabilities.

The routes are always registered, so OpenAPI never depends on the settings. A wrong shape is a 422 first.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, Query, Request, Security, UploadFile
from fastapi import Path as PathParam
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from redis import Redis
from redis.exceptions import RedisError
from rq import Worker

from ..auth import api_key_scheme
from ..config import MAX_UPLOAD_BYTES, Settings
from .models import (
    IDEMPOTENCY_KEY,
    JOB_ID,
    ApiError,
    ApiErrorCode,
    Capabilities,
    ErrorResponse,
    FieldError,
    FusionMethods,
    JobPage,
    JobState,
    JobStatus,
    MatchingMethods,
    MethodAvailability,
    SingleJobRequest,
)

CAPABILITIES_KEY = "tm:capabilities"  # written by each worker at start
REDIS_TIMEOUT_S = 1
JobIdPath = Annotated[str, PathParam(pattern=JOB_ID, description="A job's id: 16 lowercase hex digits.")]
JOB_PATHS = ("/api/jobs", "/api/capabilities")
STUB_MESSAGE = "Job routes are being built (MS4 phase B)."
IdempotencyKeyHeader = Header(
    default=None,
    alias="Idempotency-Key",
    description=(
        "A random string of 8 to 128 letters, digits, '_' or '-'. A repeated request with the same key "
        "returns the first job instead of starting another."
    ),
)
STATUS_TEXT = {
    400: "The Idempotency-Key header is missing or malformed.",
    404: "No such job.",
    409: "The key was used for a different request, or the job is not in a state this request needs.",
    413: "The file or the table is larger than the limits in /api/capabilities.",
    422: "The request, the CSV or the column mapping is not valid.",
    503: "Jobs are off, the queue is down, or the chosen method is unavailable.",
}


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": ErrorResponse, "description": STATUS_TEXT[s]} for s in statuses}


def _refuse(status: int, code: ApiErrorCode, message: str) -> JSONResponse:
    body = ErrorResponse(detail=ApiError(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json", exclude_none=True))


def _stub(settings: Settings, key: str | None = None, *, needs_key: bool = False) -> JSONResponse:
    if not settings.jobs_enabled:
        return _refuse(503, "jobs_disabled", "Background jobs are turned off on this server.")
    if needs_key and not (key and re.fullmatch(IDEMPOTENCY_KEY, key)):
        return _refuse(
            400, "idempotency_key_required", "Send an Idempotency-Key header (8 to 128 characters)."
        )
    # 501 is not an ApiErrorCode and not in the OpenAPI document: AD deletes the stubs.
    return JSONResponse(
        status_code=501, content={"detail": {"code": "not_implemented", "message": STUB_MESSAGE}}
    )


def _is_job_path(path: str) -> bool:
    return path in JOB_PATHS or path.startswith("/api/jobs/")


async def request_invalid_handler(request: Request, exc: RequestValidationError) -> Response:
    """Answer a malformed job request with `request_invalid`; every other route keeps FastAPI's answer."""
    if not _is_job_path(request.url.path):
        return await request_validation_exception_handler(request, exc)
    errors = [FieldError(loc=list(e["loc"]), msg=e["msg"], type=e["type"]) for e in exc.errors()]
    body = ErrorResponse(
        detail=ApiError(code="request_invalid", message="The request is not valid.", errors=errors)
    )
    return JSONResponse(status_code=422, content=body.model_dump(mode="json"))


def _read_queue(settings: Settings) -> tuple[bool, int, dict[str, Any]]:
    """Whether Redis answers PING, how many RQ workers are alive, and what the workers reported at start."""
    redis = Redis.from_url(
        settings.redis_url, socket_connect_timeout=REDIS_TIMEOUT_S, socket_timeout=REDIS_TIMEOUT_S
    )
    try:
        redis.ping()
        workers = len(Worker.all(connection=redis))  # every RQ worker in this Redis DB, not only ours
        raw = redis.get(CAPABILITIES_KEY)
    except (RedisError, OSError):
        return False, 0, {}
    finally:
        redis.close()
    try:
        reported = json.loads(raw) if raw else {}
    except ValueError:
        reported = {}
    return True, workers, reported if isinstance(reported, dict) else {}


def _method(reported: Any, why_not: str | None) -> MethodAvailability:
    """A method's availability: the reason jobs can't run, else what the worker said about it."""
    if why_not:
        return MethodAvailability(available=False, reason=why_not)
    if not isinstance(reported, dict):
        return MethodAvailability(available=False, reason="No worker has reported this method yet.")
    reason = reported.get("reason")
    return MethodAvailability(
        available=reported.get("available") is True, reason=reason if isinstance(reason, str) else None
    )


def build_capabilities(settings: Settings) -> Capabilities:
    reachable, workers, reported = _read_queue(settings) if settings.jobs_enabled else (False, 0, {})
    available = settings.jobs_enabled and reachable and workers > 0
    why_not = None
    if not settings.jobs_enabled:
        why_not = "Background jobs are turned off on this server."
    elif not reachable:
        why_not = "The job queue is not reachable."
    elif workers == 0:
        why_not = "No worker is running."
    chunk_rows = reported.get("chunk_rows")
    base = MethodAvailability(available=available, reason=why_not)
    return Capabilities(
        jobs_enabled=settings.jobs_enabled,
        queue_reachable=reachable,
        workers=workers,
        jobs_available=available,
        max_upload_bytes=MAX_UPLOAD_BYTES,
        max_rows=settings.max_rows,
        max_columns=settings.max_columns,
        chunk_rows=chunk_rows if isinstance(chunk_rows, int) and not isinstance(chunk_rows, bool) else None,
        matching=MatchingMethods(splink=base, jev=_method(reported.get("jev_matching"), why_not)),
        fusion=FusionMethods(
            tuned=base,
            calibrated=_method(reported.get("calibrated"), why_not),
            jev=_method(reported.get("jev"), why_not),
        ),
    )


def build_jobs_router(settings: Settings) -> APIRouter:
    router = APIRouter(dependencies=[Security(api_key_scheme)], tags=["jobs"])

    @router.post(
        "/api/jobs/batch",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 409, 413, 422, 503),
    )
    async def create_batch_job(
        file: UploadFile = File(..., description="The CSV."),
        spec: str = Form(..., description="A JobSpec as JSON text: source name, column mapping, methods."),
        idempotency_key: str | None = IdempotencyKeyHeader,
    ) -> Response:
        """Upload a CSV with its confirmed column mapping and queue a job for it."""
        return _stub(settings, idempotency_key, needs_key=True)

    @router.post(
        "/api/jobs/single",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 409, 422, 503),
    )
    async def create_single_job(
        body: SingleJobRequest, idempotency_key: str | None = IdempotencyKeyHeader
    ) -> Response:
        """Queue a job for one company typed in by hand."""
        return _stub(settings, idempotency_key, needs_key=True)

    @router.get("/api/jobs", response_model=JobPage, responses=_errors(422, 503))
    def list_jobs(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        state: JobState | None = Query(default=None, description="Only jobs in this state."),
    ) -> Response:
        """Jobs, newest first."""
        return _stub(settings)

    @router.get("/api/jobs/{job_id}", response_model=JobStatus, responses=_errors(404, 422, 503))
    def get_job(job_id: JobIdPath) -> Response:
        """One job's state, stage and chunk progress."""
        return _stub(settings)

    @router.post(
        "/api/jobs/{job_id}/retry",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first retry."}}
        | _errors(400, 404, 409, 422, 503),
    )
    def retry_job(job_id: JobIdPath, idempotency_key: str | None = IdempotencyKeyHeader) -> Response:
        """Queue a new job from a failed one. The new job has `retry_of` set."""
        return _stub(settings, idempotency_key, needs_key=True)

    @router.get("/api/capabilities", response_model=Capabilities)
    def capabilities() -> Capabilities:
        """What this server can do now: whether jobs are on, the queue answers, and which methods work."""
        return build_capabilities(settings)

    return router
