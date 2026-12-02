"""Pasted-text extraction route."""

import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Security
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ..auth import api_key_scheme
from ..config import Settings
from ..jobs.models import ApiError, ErrorResponse
from .models import ExtractRequest, ExtractResponse
from .service import Extractor, Limiter, VertexExtractor, read_company

logger = logging.getLogger("trustmerge.api.extract")
MAX_EXTRACT_BODY_BYTES = 262_144


class ExtractBodyMiddleware:
    """Reject bad extract headers before FastAPI reads a request body."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/api/extract":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        lengths = headers.getlist("content-length")
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if (
            len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdecimal()
            or content_type != "application/json"
        ):
            await _error(422, "request_invalid", "The request is not valid.")(scope, receive, send)
            return
        length = lengths[0].lstrip("0") or "0"
        if len(length) > len(str(MAX_EXTRACT_BODY_BYTES)) or int(length) > MAX_EXTRACT_BODY_BYTES:
            await _error(413, "text_too_long", "The request body is too large. Paste a shorter part.")(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)


def extract_available(settings: Settings) -> bool:
    if not settings.extract_enabled:
        return False
    if settings.extract_auth == "adc":
        return True
    path = Path(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", ""))
    try:
        if not path.is_file():
            return False
        credential = json.loads(path.read_text())
        return isinstance(credential, dict) and credential.get("type") == "service_account"
    except (OSError, ValueError):
        return False


def build_extract_router(
    settings: Settings, extractor: Extractor | None = None, clock: Callable[[], float] = time.monotonic
) -> APIRouter:
    router = APIRouter(dependencies=[Security(api_key_scheme)])
    limiter = Limiter(settings.extract_per_minute, clock)

    @router.post(
        "/api/extract",
        response_model=ExtractResponse,
        tags=["extract"],
        responses={
            413: {"model": ErrorResponse, "description": "The pasted text is too long."},
            422: {"model": ErrorResponse, "description": "The request is not valid."},
            429: {"model": ErrorResponse, "description": "Too many text-reading requests are running."},
            502: {"model": ErrorResponse, "description": "The text could not be read."},
            503: {"model": ErrorResponse, "description": "Reading pasted text is unavailable."},
        },
    )
    def extract(body: ExtractRequest) -> JSONResponse:
        """Read one pasted company description into a form, with supporting quotes."""
        started = time.monotonic()
        if not settings.extract_enabled:
            return _error(503, "extract_disabled", "Reading pasted text is turned off on this server.")
        if not extract_available(settings) and extractor is None:
            return _error(
                503,
                "extract_unavailable",
                "Reading pasted text needs Google credentials, and none are set up on this server.",
            )
        retry_after = limiter.acquire()
        if retry_after is not None:
            return _error(
                429,
                "extract_rate_limited",
                "Too many requests to read text. Try again in a minute.",
                retry_after,
            )
        try:
            model_reply = (
                extractor.generate(body.text) if extractor else VertexExtractor(settings).generate(body.text)
            )
            answer = read_company(body.text, model_reply)
            response = JSONResponse(content=answer.model_dump(mode="json"))
        except Exception as exc:
            logger.warning(
                "extract outcome=extract_failed chars=%d ms=%d error_type=%s",
                len(body.text),
                int((time.monotonic() - started) * 1000),
                type(exc).__name__,
            )
            return _error(
                502, "extract_failed", "The text could not be read. Try again, or fill in the form by hand."
            )
        finally:
            limiter.slots.release()
        logger.info(
            "extract outcome=ok chars=%d kept=%d dropped=%d model=%s ms=%d "
            "in_tokens=%s out_tokens=%s thought_tokens=%s",
            len(body.text),
            len(answer.fields),
            len(answer.dropped),
            answer.model,
            int((time.monotonic() - started) * 1000),
            model_reply.input_tokens,
            model_reply.output_tokens,
            model_reply.thought_tokens,
        )
        return response

    return router


def _error(status: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    body = ErrorResponse(detail=ApiError(code=code, message=message))
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"), headers=headers)
