"""Use a first-party browser cookie to keep public submissions private."""

from __future__ import annotations

import hashlib
import re
import secrets

from fastapi import Request, Response
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings
from .validate import JobRefusal

COOKIE_NAME = "__Host-tm-job-session"
MAX_AGE_SECONDS = 30 * 24 * 60 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _token(request: Request) -> str | None:
    value = request.cookies.get(COOKIE_NAME)
    return value if value and TOKEN.fullmatch(value) else None


def session_subject(request: Request) -> str | None:
    token = _token(request)
    return hashlib.sha256(token.encode()).hexdigest() if token else None


def ensure_browser_session(request: Request, response: Response) -> None:
    response.set_cookie(
        COOKIE_NAME,
        _token(request) or secrets.token_urlsafe(32),
        max_age=MAX_AGE_SECONDS,
        secure=True,
        httponly=True,
        samesite="strict",
        path="/",
    )


def check_browser_origin(request: Request, settings: Settings) -> None:
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and (
        request.headers.get("origin") not in settings.cloud_trusted_origins
    ):
        raise JobRefusal(
            403, "origin_forbidden", "Open the job form on this site to submit or save a review."
        )


def require_browser_subject(request: Request) -> str:
    subject = session_subject(request)
    if not subject:
        raise JobRefusal(401, "missing_subject", "Open the job form in a browser with cookies enabled.")
    return subject


class CloudApiCachePolicy:
    """Keep private cloud API data and session responses out of shared caches."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["cache-control"] = "no-store"
            await send(message)

        await self.app(scope, receive, no_store)
