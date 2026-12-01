import asyncio
import base64
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

logger = logging.getLogger("trustmerge.mcp.api_client")

API_CODES = {
    "extract_disabled",
    "extract_unavailable",
    "text_too_long",
    "extract_rate_limited",
    "extract_failed",
    "jobs_disabled",
    "queue_unavailable",
    "method_unavailable",
    "source_name_taken",
    "idempotency_conflict",
    "request_invalid",
    "job_not_found",
    "job_not_failed",
}


class ApiProblem(Exception):
    def __init__(self, code: str, message: str, status_code: int | None = None) -> None:
        self.code, self.message, self.status_code = code, message, status_code
        super().__init__(f"{code}: {message}")


class CloudRunIdentityToken:
    """Fetch and reuse an ID token within FastMCP's single server event-loop lifetime."""

    def __init__(self, audience: str, fetch: Callable[[str], str] | None = None) -> None:
        self.audience = audience
        self._fetch = fetch or _fetch_google_id_token
        self._token: str | None = None
        self._refresh_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> str:
        if self._token and time.time() < self._refresh_at:
            return self._token
        async with self._lock:
            if self._token and time.time() < self._refresh_at:
                return self._token
            token = await asyncio.to_thread(self._fetch, self.audience)
            self._token = token
            # A token already inside the five-minute margin is refreshed on the next request too.
            self._refresh_at = _token_expiry(token) - 300
            return token


def _fetch_google_id_token(audience: str) -> str:
    from google.auth.transport import Response
    from google.auth.transport.requests import Request
    from google.oauth2.id_token import fetch_id_token

    request = Request()

    def request_with_timeout(*args: Any, **kwargs: Any) -> Response:
        kwargs.setdefault("timeout", 10)
        return request(*args, **kwargs)

    return fetch_id_token(request_with_timeout, audience)


def _token_expiry(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return time.time() + 300


class ApiClient:
    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
        identity_token: CloudRunIdentityToken | None = None,
    ) -> None:
        self.base_url = base_url
        self.headers = {"X-API-Key": api_key} if api_key else {}
        self.transport = transport
        self.identity_token = identity_token

    async def request(self, method: str, path: str, *, timeout: float = 10, **kwargs: Any) -> httpx.Response:
        headers = httpx.Headers(kwargs.pop("headers", None))
        if self.identity_token:
            try:
                headers["Authorization"] = f"Bearer {await self.identity_token.get()}"
            except Exception as exc:
                logger.warning("cloud_run_identity_token outcome=failed error_type=%s", type(exc).__name__)
                raise ApiProblem(
                    "api_unreachable", "The TrustMerge API identity token could not be obtained."
                ) from None
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, headers=self.headers, transport=self.transport, timeout=timeout
            ) as client:
                response = await client.request(method, path, headers=headers, **kwargs)
        except (httpx.TimeoutException, httpx.RequestError):
            raise ApiProblem(
                "api_unreachable", f"The TrustMerge API at {self.base_url} did not answer."
            ) from None
        if response.is_success:
            return response
        if response.status_code == 401:
            raise ApiProblem("api_unauthorized", "The TrustMerge API refused the API key. Check TM_API_KEY.")
        code = message = None
        try:
            body: Any = response.json()
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, dict):
                code, message = detail.get("code"), detail.get("message")
        except ValueError:
            pass
        if isinstance(code, str) and code in API_CODES and isinstance(message, str):
            raise ApiProblem(code, message[:300], response.status_code)
        raise ApiProblem(
            "api_error", f"The TrustMerge API answered HTTP {response.status_code}.", response.status_code
        )
