"""Verify Google Identity-Aware Proxy assertions on the dedicated browser API."""

from __future__ import annotations

import jwt
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .auth import IAP_UNAVAILABLE_ROUTE, REFUSED_ROUTE, REFUSED_SCOPE_KEY

IAP_JWKS = "https://www.gstatic.com/iap/verify/public_key-jwk"
IAP_ISSUER = "https://cloud.google.com/iap"


class IapMiddleware:
    def __init__(self, app: ASGIApp, audience: str, allowed_emails: frozenset[str]) -> None:
        self.app = app
        self.audience = audience
        self.allowed_emails = allowed_emails
        self.keys = jwt.PyJWKClient(IAP_JWKS, lifespan=300, timeout=5)

    def subject(self, token: str) -> str:
        key = self.keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["ES256"],
            audience=self.audience,
            issuer=IAP_ISSUER,
            options={"require": ["aud", "iss", "iat", "exp", "email", "sub"], "strict_aud": True},
        )
        email, subject = claims["email"], claims["sub"]
        if not isinstance(email, str) or not isinstance(subject, str) or not subject.strip():
            raise jwt.InvalidTokenError("Invalid identity")
        if email.lower() not in self.allowed_emails:
            raise PermissionError
        return subject

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != "/api/health":
            tokens = Headers(scope=scope).getlist("x-goog-iap-jwt-assertion")
            try:
                if len(tokens) != 1 or not tokens[0]:
                    raise jwt.InvalidTokenError("Expected one assertion")
                subject = await run_in_threadpool(self.subject, tokens[0])
            except jwt.PyJWKClientConnectionError:
                scope[REFUSED_SCOPE_KEY] = IAP_UNAVAILABLE_ROUTE
                await JSONResponse(
                    {"detail": "Sign-in verification unavailable"},
                    status_code=503,
                    headers={"Retry-After": "5"},
                )(scope, receive, send)
                return
            except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
                status = 401
            except PermissionError:
                status = 403
            else:
                scope.setdefault("state", {})["iap_subject"] = subject
                await self.app(scope, receive, send)
                return
            scope[REFUSED_SCOPE_KEY] = REFUSED_ROUTE
            await JSONResponse({"detail": "Access denied"}, status_code=status)(scope, receive, send)
            return
        await self.app(scope, receive, send)
