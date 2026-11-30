"""The job routes. Stubs for now: 503 `jobs_disabled` when jobs are off, else 501 `not_implemented`.

The routes are always registered, so the OpenAPI document never depends on the settings. Request-shape errors
come first (422, from FastAPI), so the stubs check the settings inside the route, after validation.
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, Request, Security, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from ..auth import api_key_scheme
from ..config import MAX_UPLOAD_BYTES, Settings
from .models import (
    ApiError,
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
JOB_PATHS = ("/api/jobs", "/api/capabilities")


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": ErrorResponse, "description": STATUS_TEXT[s]} for s in statuses}


def _api_error(status: int, code: str, message: str) -> HTTPException:
    body = ApiError.model_construct(code=code, message=message)  # not_implemented is not an ApiErrorCode
    return HTTPException(status_code=status, detail=body.model_dump(exclude={"errors"}))


def _stub(settings: Settings) -> NoReturn:
    if not settings.jobs_enabled:
        raise _api_error(503, "jobs_disabled", "Background jobs are turned off on this server.")
    raise _api_error(501, "not_implemented", "This job route is not built yet.")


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
    ) -> JobStatus:
        """Upload a CSV with its confirmed column mapping and queue a job for it."""
        _stub(settings)

    @router.post(
        "/api/jobs/single",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 409, 422, 503),
    )
    async def create_single_job(
        body: SingleJobRequest,
        idempotency_key: str | None = IdempotencyKeyHeader,
    ) -> JobStatus:
        """Queue a job for one company typed in by hand."""
        _stub(settings)

    @router.get("/api/jobs", response_model=JobPage, responses=_errors(422, 503))
    def list_jobs(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        state: JobState | None = Query(default=None, description="Only jobs in this state."),
    ) -> JobPage:
        """Jobs, newest first."""
        _stub(settings)

    @router.get("/api/jobs/{job_id}", response_model=JobStatus, responses=_errors(404, 422, 503))
    def get_job(job_id: str) -> JobStatus:
        """One job's state, stage and chunk progress."""
        _stub(settings)

    @router.post(
        "/api/jobs/{job_id}/retry",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first retry."}}
        | _errors(400, 404, 409, 422, 503),
    )
    def retry_job(
        job_id: str,
        idempotency_key: str | None = IdempotencyKeyHeader,
    ) -> JobStatus:
        """Queue a new job from a failed one. The new job has `retry_of` set."""
        _stub(settings)

    @router.get("/api/capabilities", response_model=Capabilities)
    def capabilities() -> Capabilities:
        """What this server can do now: whether jobs are on, the queue answers, and which methods work."""
        reason = "Not built yet." if settings.jobs_enabled else "Background jobs are turned off here."
        off = MethodAvailability(available=False, reason=reason)
        return Capabilities(
            jobs_enabled=settings.jobs_enabled,
            queue_reachable=False,
            workers=0,
            jobs_available=False,
            max_upload_bytes=MAX_UPLOAD_BYTES,
            max_rows=settings.max_rows,
            max_columns=settings.max_columns,
            chunk_rows=None,
            matching=MatchingMethods(splink=off, jev=off),
            fusion=FusionMethods(tuned=off, calibrated=off, jev=off),
        )

    return router
