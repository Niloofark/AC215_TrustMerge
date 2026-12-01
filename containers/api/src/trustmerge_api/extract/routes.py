"""Pasted-text extraction route. The implementation arrives after the contract commit."""

from fastapi import APIRouter, Security
from fastapi.responses import JSONResponse

from ..auth import api_key_scheme
from ..jobs.models import ApiError, ErrorResponse
from .models import ExtractRequest, ExtractResponse


def build_extract_router() -> APIRouter:
    router = APIRouter(dependencies=[Security(api_key_scheme)])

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
        error = ErrorResponse(
            detail=ApiError(
                code="extract_disabled", message="Reading pasted text is turned off on this server."
            )
        )
        return JSONResponse(status_code=503, content=error.model_dump(mode="json", exclude_none=True))

    return router
