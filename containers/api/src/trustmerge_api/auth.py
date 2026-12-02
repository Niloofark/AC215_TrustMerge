"""The API key: with TM_API_KEY set, every request needs the header X-API-Key with exactly that value.

The check is ApiKeyMiddleware, which main.py puts inside the request-logging middleware (so a refusal is
logged like any other 4xx, as status 401) and inside CORS (so a browser can read the refusal, and a CORS
preflight is answered before it gets here). It runs before routing, so a refused request never reaches a route
and its body, a large upload for example, is never read.

api_key_scheme only describes the header in the OpenAPI document (it shows as Swagger UI's Authorize button
and as `security` on the protected routes). It reads the header and never refuses a request.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable

from fastapi.security import APIKeyHeader
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

API_KEY_HEADER = "X-API-Key"
# Set in the scope of a refused request. Routing has not run, so the request has no route template; the
# request log and the metrics (observability.route_label) use this name for it instead of "unmatched".
REFUSED_ROUTE = "unauthorized"
IAP_UNAVAILABLE_ROUTE = "iap_unavailable"
REFUSED_SCOPE_KEY = "trustmerge_refused_route"

api_key_scheme = APIKeyHeader(
    name=API_KEY_HEADER,
    auto_error=False,
    description="The API key. Not needed for the deployed API's /api/health or for these docs.",
)


class ApiKeyMiddleware:
    """Answer 401 unless the request carries the right X-API-Key, except for the open paths and OPTIONS.

    The key is compared in constant time and never appears in the refusal, which is the same for a missing and
    a wrong key. Only HTTP requests are checked: the API has no WebSocket routes, and the server's own
    lifespan messages must pass.
    """

    def __init__(self, app: ASGIApp, api_key: str, open_paths: Iterable[str] = ()) -> None:
        self.app = app
        self.expected = api_key.encode("utf-8")
        self.open_paths = frozenset(open_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] == "OPTIONS" or scope["path"] in self.open_paths:
            await self.app(scope, receive, send)
            return
        # Starlette decodes header values as latin-1, so encoding them the same way gives back the bytes sent.
        supplied = Headers(scope=scope).get(API_KEY_HEADER, "").encode("latin-1")
        if hmac.compare_digest(supplied, self.expected):
            await self.app(scope, receive, send)
            return
        scope[REFUSED_SCOPE_KEY] = REFUSED_ROUTE
        refusal = JSONResponse(
            {"detail": f"Missing or wrong API key ({API_KEY_HEADER})."},
            status_code=401,
            headers={"WWW-Authenticate": "APIKey"},
        )
        await refusal(scope, receive, send)
