from typing import Any

import httpx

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


class ApiClient:
    def __init__(
        self, base_url: str, api_key: str | None, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.base_url = base_url
        self.headers = {"X-API-Key": api_key} if api_key else {}
        self.transport = transport

    async def request(self, method: str, path: str, *, timeout: float = 10, **kwargs: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, headers=self.headers, transport=self.transport, timeout=timeout
            ) as client:
                response = await client.request(method, path, **kwargs)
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
