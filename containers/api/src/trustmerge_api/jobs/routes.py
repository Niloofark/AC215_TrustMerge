"""The job routes: start a job from a CSV or one company, follow it, retry it, and say what the server can do.

The routes are always registered, so OpenAPI never depends on the settings. A wrong shape is a 422 first.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, Query, Request, Security, UploadFile
from fastapi import Path as PathParam
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..auth import api_key_scheme
from ..config import MAX_UPLOAD_BYTES, Settings
from ..extract.models import EXTRACT_MAX_CHARS
from ..extract.routes import extract_available
from .models import (
    IDEMPOTENCY_KEY,
    JOB_ID,
    ApiError,
    ApiErrorCode,
    Capabilities,
    ErrorResponse,
    ExtractAvailability,
    FieldError,
    FusionMethods,
    InputKind,
    JobPage,
    JobSpec,
    JobState,
    JobStatus,
    MatchingMethods,
    MethodAvailability,
    SingleJobRequest,
)
from .queue import QUEUE_ERRORS, RedisHandle, enqueue_prepare, prepare_in_rq, read_queue
from .store import SCHEMA_VERSION, JobStore, job_folder, write_job_folder
from .validate import (
    JobRefusal,
    check_available,
    check_combination,
    check_ids,
    check_mappings,
    check_source_name,
    parse_spec,
    read_csv,
    single_input,
)

logger = logging.getLogger("trustmerge.api")

JobIdPath = Annotated[str, PathParam(pattern=JOB_ID, description="A job's id: 16 lowercase hex digits.")]
JOB_PATHS = ("/api/jobs", "/api/capabilities", "/api/extract")
IdempotencyKeyHeader = Header(
    default=None,
    alias="Idempotency-Key",
    description=(
        "A random string of 8 to 128 letters, digits, '_' or '-'. A repeated request with the same key "
        "returns the first job instead of starting another."
    ),
)
STATUS_TEXT = {
    401: "Open the job form in a browser with cookies enabled.",
    403: "The request origin is not allowed.",
    400: "The Idempotency-Key header is missing or malformed.",
    404: "No such job.",
    409: "The key was used for a different request, or the job is not in a state this request needs.",
    413: "The file or the table is larger than the limits in /api/capabilities.",
    422: "The request, the CSV or the column mapping is not valid.",
    503: "Jobs are off, the queue is down, or the chosen method is unavailable.",
}
FILES_READY_WAIT_S = 5.0
FILES_READY_RECOVERY_S = 0.1


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": ErrorResponse, "description": STATUS_TEXT[s]} for s in statuses}


def _refuse(
    status: int, code: ApiErrorCode, message: str, errors: list[FieldError] | None = None
) -> JSONResponse:
    body = ErrorResponse(detail=ApiError(code=code, message=message, errors=errors))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json", exclude_none=True))


def _is_job_path(path: str) -> bool:
    return path in JOB_PATHS or path.startswith("/api/jobs/")


def _request_invalid(errors: list[FieldError]) -> JSONResponse:
    return _refuse(422, "request_invalid", "The request is not valid.", errors)


async def request_invalid_handler(request: Request, exc: RequestValidationError) -> Response:
    """Answer a malformed job request with `request_invalid`; every other route keeps FastAPI's answer."""
    if not _is_job_path(request.url.path):
        return await request_validation_exception_handler(request, exc)
    if request.url.path == "/api/extract" and any(
        error["type"] == "string_too_long" and error["loc"] == ("body", "text") for error in exc.errors()
    ):
        return _refuse(
            413, "text_too_long", "The text has more than 20,000 characters. Paste a shorter part."
        )
    return _request_invalid(
        [FieldError(loc=list(e["loc"]), msg=e["msg"], type=e["type"]) for e in exc.errors()]
    )


async def job_http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
    """A multipart body FastAPI can't parse is a plain 400; a job route answers `request_invalid`."""
    if _is_job_path(request.url.path) and exc.status_code == 400 and isinstance(exc.detail, str):
        return _request_invalid(
            [FieldError(loc=["body"], msg="The request body could not be read.", type="body_invalid")]
        )
    return await http_exception_handler(request, exc)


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


def build_capabilities(settings: Settings, handle: RedisHandle) -> Capabilities:
    reachable, workers, reported = read_queue(handle) if settings.jobs_enabled else (False, 0, {})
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
    can_extract = extract_available(settings)
    return Capabilities(
        jobs_enabled=settings.jobs_enabled,
        queue_reachable=reachable,
        workers=workers,
        jobs_available=available,
        job_form_url=settings.job_form_url,
        max_upload_bytes=MAX_UPLOAD_BYTES,
        max_rows=settings.max_rows,
        max_columns=settings.max_columns,
        chunk_rows=chunk_rows if isinstance(chunk_rows, int) and not isinstance(chunk_rows, bool) else None,
        jev_max_rows=settings.jev_max_rows,
        matching=MatchingMethods(splink=base, jev=_method(reported.get("jev_matching"), why_not)),
        fusion=FusionMethods(
            tuned=base,
            calibrated=_method(reported.get("calibrated"), why_not),
            jev=_method(reported.get("jev"), why_not),
        ),
        extract=ExtractAvailability(
            available=can_extract,
            reason=None
            if can_extract
            else (
                "Reading pasted text is turned off on this server."
                if not settings.extract_enabled
                else "No Google credentials are set up for reading pasted text."
            ),
            model=settings.extract_model if can_extract else None,
            max_chars=EXTRACT_MAX_CHARS,
        ),
    )


def _utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _status_response(status: JobStatus | None, code: int) -> JSONResponse:
    if status is None:
        raise RuntimeError("a job vanished from Redis while it was being answered")
    return JSONResponse(status_code=code, content=status.model_dump(mode="json"))


def _clean_filename(name: str | None) -> str:
    base = PurePosixPath((name or "").replace("\\", "/")).name[:255]
    return base or "upload.csv"


class JobService:
    """What the routes share: the Redis client, the settings and the create-or-replay flow."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.handle = RedisHandle(settings.redis_url)

    def gate(self, key: str | None = None, *, needs_key: bool = False) -> str:
        """Jobs are on, and a POST has a valid Idempotency-Key. Returns the key ("" if none is needed)."""
        if not self.settings.jobs_enabled:
            raise JobRefusal(503, "jobs_disabled", "Background jobs are turned off on this server.")
        if needs_key and not (key and re.fullmatch(IDEMPOTENCY_KEY, key)):
            raise JobRefusal(
                400, "idempotency_key_required", "Send an Idempotency-Key header (8 to 128 characters)."
            )
        return key or ""

    def open_store(self) -> JobStore:
        try:
            redis = self.handle.get()
            redis.ping()
        except QUEUE_ERRORS:
            raise JobRefusal(
                503, "queue_unavailable", "The job queue is not reachable. Try again in a moment."
            ) from None
        return JobStore(redis)

    def capabilities(self) -> Capabilities:
        return build_capabilities(self.settings, self.handle)

    def existing(self, store: JobStore, key: str, request_hash: str) -> JSONResponse | None:
        """A request that repeats an earlier one: that job (200), or 409 when the body differs."""
        started = time.monotonic()
        while True:
            entry = store.lookup_idempotency(key)
            if entry is None:
                return None
            if entry.request_hash != request_hash:
                raise JobRefusal(
                    409,
                    "idempotency_conflict",
                    "This Idempotency-Key was already used for a different request.",
                )
            record = store.record(entry.job_id)
            if record is None:
                if store.lookup_idempotency(key) is None:
                    return None
                raise JobRefusal(
                    409, "idempotency_conflict", "The job for this key no longer exists. Use a new key."
                )
            folder_ready = job_folder(self.settings.jobs_dir, entry.job_id).is_dir()
            if store.files_ready(entry.job_id):
                pending = "enqueued_at" not in record and record.get("state") == "queued"
                if pending:
                    if prepare_in_rq(store.redis, entry.job_id):
                        store.mark_enqueued(entry.job_id, _utc(datetime.now(UTC)))
                    else:
                        self.enqueue(store, entry.job_id)
                return _status_response(store.status(entry.job_id), 200)
            elapsed = time.monotonic() - started
            if folder_ready and elapsed >= FILES_READY_RECOVERY_S:
                pending = "enqueued_at" not in record and record.get("state") == "queued"
                if pending:
                    if prepare_in_rq(store.redis, entry.job_id):
                        store.mark_enqueued(entry.job_id, _utc(datetime.now(UTC)))
                    else:
                        self.enqueue(store, entry.job_id)
                store.mark_files_ready(entry.job_id)
                return _status_response(store.status(entry.job_id), 200)
            if elapsed >= FILES_READY_WAIT_S:
                raise JobRefusal(
                    503,
                    "queue_unavailable",
                    "The job files are still being created. Send the same request again.",
                )
            time.sleep(0.01)

    def enqueue(self, store: JobStore, job_id: str) -> None:
        try:
            enqueue_prepare(store.redis, job_id)
        except RedisError:
            raise JobRefusal(
                503, "queue_unavailable", "The job could not be queued. Send the same request again."
            ) from None
        store.mark_enqueued(job_id, _utc(datetime.now(UTC)))

    def accept(
        self,
        store: JobStore,
        *,
        key: str,
        request_hash: str,
        job_id: str,
        spec: dict[str, Any],
        csv_bytes: bytes,
    ) -> JSONResponse:
        """Create the job (key and record together), write its folder, queue `prepare`. 201 with the job."""
        now = datetime.now(UTC)
        spec = {**spec, "job_id": job_id, "created_at": _utc(now)}
        record = {
            "job_id": job_id,
            "schema_version": SCHEMA_VERSION,
            "input_kind": spec["input_kind"],
            "source_name": spec["source_name"],
            "n_rows": str(spec["n_rows"]),
            "matching_method": spec["matching_method"],
            "fusion_method": spec["fusion_method"],
            "state": "queued",
            "stage": "queued",
            "created_at": spec["created_at"],
            "idempotency_key": key,
        }
        for field in ("filename", "retry_of"):
            if spec[field]:
                record[field] = spec[field]
        retry_of = spec.get("retry_of")
        for _ in range(2):
            winner = (
                store.create_retry(key, request_hash, retry_of, record, now.timestamp())
                if retry_of
                else job_id
                if store.create(key, request_hash, record, now.timestamp())
                else None
            )
            if winner != job_id:
                repeat = self.existing(store, key, request_hash)
                if repeat is not None:
                    return repeat
                continue
            try:
                write_job_folder(self.settings.jobs_dir, job_id, spec, csv_bytes)
            except BaseException:
                try:
                    store.discard(key, job_id, retry_of)
                except RedisError:
                    logger.exception("could not remove job %s after its folder failed", job_id)
                raise
            self.enqueue(store, job_id)
            store.mark_files_ready(job_id)
            return _status_response(store.status(job_id), 201)
        raise JobRefusal(
            503, "queue_unavailable", "The job could not be created. Send the same request again."
        )


def _answer(work: Callable[[], Response]) -> Response:
    """Run a route's work; a refusal or a queue that fails becomes the matching error answer."""
    try:
        return work()
    except JobRefusal as refusal:
        return _refuse(refusal.status, refusal.code, refusal.message, refusal.errors)
    except RedisError:
        return _refuse(503, "queue_unavailable", "The job queue is not reachable. Try again in a moment.")


def _batch_hash(raw: bytes, spec_text: str) -> str:
    digest = hashlib.sha256(raw)
    digest.update(b"\0")
    digest.update(spec_text.encode())
    return digest.hexdigest()


def _single_hash(body: SingleJobRequest) -> str:
    canonical = json.dumps(body.model_dump(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _retry_hash(job_id: str) -> str:
    return hashlib.sha256(f"retry:{job_id}".encode()).hexdigest()


def build_jobs_router(settings: Settings) -> APIRouter:
    router = APIRouter(dependencies=[Security(api_key_scheme)], tags=["jobs"])
    jobs = JobService(settings)

    @router.post(
        "/api/jobs/batch",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 409, 413, 422, 503),
    )
    def create_batch_job(
        file: UploadFile = File(..., description="The CSV."),
        spec: str = Form(..., description="A JobSpec as JSON text: source name, column mapping, methods."),
        idempotency_key: str | None = IdempotencyKeyHeader,
    ) -> Response:
        """Upload a CSV with its confirmed column mapping and queue a job for it."""

        def work() -> Response:
            key = jobs.gate(idempotency_key, needs_key=True)
            raw = file.file.read(MAX_UPLOAD_BYTES + 1)
            if len(raw) > MAX_UPLOAD_BYTES:
                raise JobRefusal(413, "file_too_large", "The file is larger than 25 MB.")
            store = jobs.open_store()
            request_hash = _batch_hash(raw, spec)
            if (repeat := jobs.existing(store, key, request_hash)) is not None:
                return repeat
            frame = read_csv(raw, settings.max_rows, settings.max_columns)
            job_spec = parse_spec(spec)
            check_mappings(job_spec.mappings, list(frame.columns))
            id_column = next(m.source_column for m in job_spec.mappings if m.target_column == "id")
            check_ids(frame, id_column, job_spec.source_name)
            check_source_name(job_spec.source_name, settings.baseline_sources)
            check_combination(job_spec.matching_method, job_spec.fusion_method)
            check_available(jobs.capabilities(), job_spec.matching_method, job_spec.fusion_method, len(frame))
            return jobs.accept(
                store,
                key=key,
                request_hash=request_hash,
                job_id=secrets.token_hex(8),
                spec=_spec_json(
                    job_spec,
                    input_kind="batch",
                    filename=_clean_filename(file.filename),
                    n_rows=len(frame),
                    n_columns=len(frame.columns),
                ),
                csv_bytes=raw,
            )

        return _answer(work)

    @router.post(
        "/api/jobs/single",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first job."}}
        | _errors(400, 409, 422, 503),
    )
    def create_single_job(
        body: SingleJobRequest, idempotency_key: str | None = IdempotencyKeyHeader
    ) -> Response:
        """Queue a job for one company typed in by hand."""

        def work() -> Response:
            key = jobs.gate(idempotency_key, needs_key=True)
            store = jobs.open_store()
            request_hash = _single_hash(body)
            if (repeat := jobs.existing(store, key, request_hash)) is not None:
                return repeat
            job_id = secrets.token_hex(8)
            entry = single_input(body, job_id)
            check_source_name(body.source_name, settings.baseline_sources)
            check_combination(body.matching_method, body.fusion_method)
            check_available(jobs.capabilities(), body.matching_method, body.fusion_method, 1)
            job_spec = JobSpec(
                source_name=body.source_name,
                mappings=entry.mappings,
                matching_method=body.matching_method,
                fusion_method=body.fusion_method,
            )
            return jobs.accept(
                store,
                key=key,
                request_hash=request_hash,
                job_id=job_id,
                spec=_spec_json(
                    job_spec, input_kind="single", filename=None, n_rows=1, n_columns=entry.n_columns
                ),
                csv_bytes=entry.csv_bytes,
            )

        return _answer(work)

    @router.get("/api/jobs", response_model=JobPage, responses=_errors(422, 503))
    def list_jobs(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        state: JobState | None = Query(default=None, description="Only jobs in this state."),
    ) -> Response:
        """Jobs, newest first."""

        def work() -> Response:
            jobs.gate()
            page = jobs.open_store().page(limit, offset, state)
            return JSONResponse(content=page.model_dump(mode="json"))

        return _answer(work)

    @router.get("/api/jobs/{job_id}", response_model=JobStatus, responses=_errors(404, 422, 503))
    def get_job(job_id: JobIdPath) -> Response:
        """One job's state, stage and chunk progress."""

        def work() -> Response:
            jobs.gate()
            status = jobs.open_store().status(job_id)
            if status is None:
                raise JobRefusal(404, "job_not_found", "No job has this id.")
            return _status_response(status, 200)

        return _answer(work)

    @router.post(
        "/api/jobs/{job_id}/retry",
        response_model=JobStatus,
        status_code=201,
        responses={200: {"model": JobStatus, "description": "The same request again: the first retry."}}
        | _errors(400, 404, 409, 422, 503),
    )
    def retry_job(job_id: JobIdPath, idempotency_key: str | None = IdempotencyKeyHeader) -> Response:
        """Queue a new job from a failed one. The new job has `retry_of` set."""

        def work() -> Response:
            key = jobs.gate(idempotency_key, needs_key=True)
            store = jobs.open_store()
            request_hash = _retry_hash(job_id)
            if (repeat := jobs.existing(store, key, request_hash)) is not None:
                return repeat
            record = store.record(job_id)
            if record is None:
                raise JobRefusal(404, "job_not_found", "No job has this id.")
            if record.get("state") != "failed":
                raise JobRefusal(409, "job_not_failed", "Only a failed job can be retried.")
            folder = job_folder(settings.jobs_dir, job_id)
            try:
                old_spec = json.loads((folder / "spec.json").read_text())
                csv_bytes = (folder / "input" / "upload.csv").read_bytes()
            except (OSError, ValueError):
                raise JobRefusal(
                    404, "job_not_found", "The files of this job are gone, so it can't be retried."
                ) from None
            check_available(
                jobs.capabilities(),
                old_spec["matching_method"],
                old_spec["fusion_method"],
                old_spec["n_rows"],
            )
            return jobs.accept(
                store,
                key=key,
                request_hash=request_hash,
                job_id=secrets.token_hex(8),
                spec={**old_spec, "retry_of": job_id},
                csv_bytes=csv_bytes,
            )

        return _answer(work)

    @router.get("/api/capabilities", response_model=Capabilities)
    def capabilities() -> Capabilities:
        """What this server can do now: whether jobs are on, the queue answers, and which methods work."""
        return jobs.capabilities()

    return router


def _spec_json(
    spec: JobSpec, *, input_kind: InputKind, filename: str | None, n_rows: int, n_columns: int
) -> dict[str, Any]:
    """The `spec.json` content (shared_formats/job_spec.schema.json) without `job_id` and `created_at`."""
    return {
        "input_kind": input_kind,
        "source_name": spec.source_name,
        "mappings": [m.model_dump() for m in spec.mappings],
        "matching_method": spec.matching_method,
        "fusion_method": spec.fusion_method,
        "filename": filename,
        "n_rows": n_rows,
        "n_columns": n_columns,
        "retry_of": None,
    }
