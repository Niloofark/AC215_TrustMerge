"""Check Google ID tokens on MCP HTTP requests before any MCP handling."""

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, TypedDict

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("trustmerge.mcp.auth")

HEALTH_PATH = "/healthz"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
JWT_SHAPE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}")
MAX_AGE = re.compile(r'(?:^|,)\s*max-age\s*=\s*"?([0-9]+)"?\s*(?:,|$)', re.IGNORECASE)

# Returns the token's claims, or raises when its signature, expiry or audience is not valid.
TokenVerifier = Callable[[str], Mapping[str, Any]]


class HttpAuth(TypedDict):
    verify: TokenVerifier
    audiences: tuple[str, ...]
    principals: tuple[str, ...]


RETRY_AFTER = 30
FORCE_EVERY = 60
# How long expired certificates stay usable while refreshes keep failing.
STALE_GRACE = 3600


def _background(fetch: Callable[[], None]) -> None:
    threading.Thread(target=fetch, name="google-certs", daemon=True).start()


def google_verifier(
    audiences: tuple[str, ...], start: Callable[[Callable[[], None]], None] = _background
) -> TokenVerifier:
    from google.auth import jwt
    from google.auth.transport.requests import Request

    request = Request()
    done = threading.Condition()
    certs: dict[str, str] = {}
    fresh_until = stale_until = retry_at = force_at = 0.0
    fetching = False

    # Ends a refresh: stores new certificates, or starts the backoff when there are none.
    def finish(fresh: dict[str, str] | None, lifetime: int = 0) -> None:
        nonlocal certs, fresh_until, stale_until, retry_at, force_at, fetching
        with done:
            now = time.monotonic()
            if fresh is None:
                retry_at = now + RETRY_AFTER
                force_at = max(force_at, retry_at)
            else:
                certs, fresh_until, stale_until = fresh, now + lifetime, now + lifetime + STALE_GRACE
            fetching = False
            done.notify_all()

    def fetch() -> None:
        fresh: dict[str, str] | None = None
        lifetime = 0
        try:
            response = request(GOOGLE_CERTS_URL, method="GET", timeout=10)
            if response.status != 200:
                raise ValueError("Could not fetch Google certificates")
            fresh = json.loads(response.data)
            if (
                not isinstance(fresh, dict)
                or not fresh
                or not all(isinstance(value, str) and value for value in fresh.values())
            ):
                raise ValueError("Invalid Google certificates")
            headers = {key.lower(): value for key, value in response.headers.items()}
            max_age = MAX_AGE.search(headers.get("cache-control", ""))
            lifetime = max(60, int(max_age[1])) if max_age else 300
        except Exception:
            fresh = None
            logger.warning("Google certificate refresh failed; retrying after backoff")
        finally:
            finish(fresh, lifetime)

    def usable() -> dict[str, str]:
        return certs if time.monotonic() < stale_until else {}

    # Only a cold cache or an unknown key ID waits for the fetch; otherwise cached certificates answer.
    def get_certs(key_id: str | None) -> dict[str, str]:
        nonlocal force_at, fetching
        with done:
            now = time.monotonic()
            cached = usable()
            if fetching:
                if cached:
                    return cached
                done.wait_for(lambda: not fetching, timeout=15)
                return usable()
            if cached and key_id is not None and key_id not in cached and now >= force_at:
                force_at = now + FORCE_EVERY
                wait = True
            elif now >= fresh_until and now >= retry_at:
                wait = not cached
            else:
                return cached
            fetching = True
        if not wait:
            try:
                start(fetch)
            except Exception:
                logger.warning("Google certificate refresh could not start; retrying after backoff")
                finish(None)
            with done:
                return usable()
        fetch()
        with done:
            return usable()

    # verify_token fetches certificates on every call; decode with the cached certificates instead.
    def verify(token: str) -> Mapping[str, Any]:
        key_id = jwt.decode_header(token).get("kid")
        certs = get_certs(key_id if isinstance(key_id, str) else None)
        if not certs:
            raise ValueError("Google certificates unavailable")
        # Checks signature, audience, iat and exp with no clock-skew allowance.
        return jwt.decode(token, certs=certs, audience=list(audiences))

    return verify


# The verifier is injectable, so the issuer and audience are checked here too rather than trusted.
def rejection(
    claims: Mapping[str, Any], audiences: tuple[str, ...], principals: frozenset[str]
) -> str | None:
    if claims.get("iss") not in GOOGLE_ISSUERS:
        return "issuer not allowed"
    if claims.get("aud") not in audiences:
        return "audience not allowed"
    if claims.get("email_verified") is not True:
        return "email not verified"
    email = claims.get("email")
    if not isinstance(email, str) or email.lower() not in principals:
        return "principal not allowed"
    return None


class GoogleIdTokenAuth:
    """ASGI middleware that answers 401 unless the caller sends an allowed Google ID token."""

    def __init__(
        self,
        app: ASGIApp,
        verify: TokenVerifier,
        audiences: tuple[str, ...],
        principals: tuple[str, ...],
    ) -> None:
        self.app, self.verify, self.audiences = app, verify, audiences
        self.principals = frozenset(p.lower() for p in principals)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or (
            scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == HEALTH_PATH
        ):
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        reason = await self._check(Headers(scope=scope).get("authorization", ""))
        if reason:
            logger.warning("Rejected MCP request: %s", reason)
            response = JSONResponse(
                {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    async def _check(self, header: str) -> str | None:
        scheme, _, token = header.partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            return "missing bearer token"
        if not JWT_SHAPE.fullmatch(token):
            return "invalid JWT shape"
        try:
            claims = await asyncio.to_thread(self.verify, token)
        except Exception as exc:
            return f"token not valid ({type(exc).__name__})"
        return rejection(claims, self.audiences, self.principals)
