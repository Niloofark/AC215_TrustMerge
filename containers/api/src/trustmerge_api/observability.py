"""Request logs and metrics for monitoring the deployed API.

Every request writes one log line. With TM_LOG_FORMAT=json (set by the Cloud Run deployment) each line is a
JSON object on stdout, which Cloud Logging parses into a structured entry: `severity` sets the level, and
the other keys land under jsonPayload, for example jsonPayload.route, jsonPayload.status and
jsonPayload.latency_ms.

GET /api/metrics serves what RequestMetrics counted since this process started. On Cloud Run each instance
counts its own requests; Cloud Monitoring's request count and latency charts cover all instances.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response
from starlette.types import Scope

from .auth import REFUSED_SCOPE_KEY

request_logger = logging.getLogger("trustmerge.api.request")
# In text mode nothing handles these lines, and uvicorn's access log covers each request. The NullHandler
# keeps Python from printing the warnings and errors on its own; the lines still reach the root's handlers.
request_logger.addHandler(logging.NullHandler())

# A client-supplied request ID is kept only if it looks like one; anything else gets a new ID.
REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")

LATENCY_WINDOW = 1000  # latencies kept per route for the percentiles

# Metrics count any other method as OTHER, so a client cannot add series by sending made-up methods.
KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


class JsonFormatter(logging.Formatter):
    """One JSON object per line, in the shape Cloud Logging reads from a container's stdout."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            # Error Reporting groups errors by the stack trace in the message.
            message = f"{message}\n{self.formatException(record.exc_info)}"
        entry = {
            "severity": record.levelname,
            "message": message,
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "logger": record.name,
        }
        # Extra fields never replace the keys above, which Cloud Logging reads.
        for key, value in getattr(record, "fields", {}).items():
            entry.setdefault(key, value)
        return json.dumps(entry, default=str)


def configure_json_logging(level: int = logging.INFO) -> None:
    """Send this app's and uvicorn's logs to stdout as JSON lines.

    uvicorn's own access log is turned off: the request middleware writes one line per request instead.
    Python warnings (from pandas, for example) are logged too, so they are not printed as plain text.
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers[:] = []
        uvicorn_logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    logging.captureWarnings(True)


def _percentile(sorted_values: list[float], q: float) -> float:
    """Nearest-rank percentile of a sorted, non-empty list."""
    rank = max(1, math.ceil(q * len(sorted_values)))
    return sorted_values[rank - 1]


class RequestMetrics:
    """Request counts and latencies per route, and reviewer decisions per action, since start."""

    def __init__(self, window: int = LATENCY_WINDOW):
        self._lock = threading.Lock()
        self._window = window
        self.started_at = datetime.now(UTC)
        self._started = time.monotonic()
        self._requests: Counter[tuple[str, str]] = Counter()
        self._errors: Counter[tuple[str, str]] = Counter()
        self._latencies: dict[tuple[str, str], deque[float]] = {}
        self._max_latency: dict[tuple[str, str], float] = {}
        self._statuses: Counter[int] = Counter()
        self._decisions: Counter[str] = Counter()

    def observe(self, method: str, route: str, status: int, latency_ms: float) -> None:
        key = (method, route)
        with self._lock:
            self._requests[key] += 1
            if status >= 500:
                self._errors[key] += 1
            self._latencies.setdefault(key, deque(maxlen=self._window)).append(latency_ms)
            self._max_latency[key] = max(self._max_latency.get(key, 0.0), latency_ms)
            self._statuses[status] += 1

    def decision_recorded(self, action: str) -> None:
        with self._lock:
            self._decisions[action] += 1

    def snapshot(self) -> dict[str, Any]:
        """The counts in the shape of models.Metrics."""
        with self._lock:
            routes = []
            for (method, route), count in sorted(self._requests.items(), key=lambda kv: (kv[0][1], kv[0][0])):
                latencies = sorted(self._latencies[(method, route)])
                routes.append(
                    dict(
                        method=method,
                        route=route,
                        requests=count,
                        server_errors=self._errors[(method, route)],
                        latency_ms_p50=round(_percentile(latencies, 0.50), 2),
                        latency_ms_p95=round(_percentile(latencies, 0.95), 2),
                        latency_ms_max=round(self._max_latency[(method, route)], 2),
                    )
                )
            return dict(
                started_at=self.started_at,
                uptime_s=round(time.monotonic() - self._started, 1),
                requests=sum(self._requests.values()),
                by_status={str(s): n for s, n in sorted(self._statuses.items())},
                routes=routes,
                decisions_recorded=dict(sorted(self._decisions.items())),
                latency_window=self._window,
            )


def route_label(scope: Scope) -> str:
    """The route template ("/api/runs/{run_id}/cells"), so each endpoint keeps one series.

    FastAPI's API routes put themselves in scope["route"]. The docs pages (/docs, /redoc, /openapi.json) are
    plain Starlette routes, which set only the endpoint; their paths are fixed, so the path is their label.
    A request the API key check refused (auth.py) never reached routing and is labelled "unauthorized".
    """
    refused = scope.get(REFUSED_SCOPE_KEY)
    if refused is not None:
        return refused
    route = scope.get("route")
    if route is not None:
        return route.path
    if scope.get("endpoint") is not None:
        return scope["path"]
    return "unmatched"


def add_request_observer(app: FastAPI, metrics: RequestMetrics, *, json_logs: bool = False) -> None:
    """Time every request, count it, log it, and return its id in the X-Request-ID header.

    With json_logs false (local runs), the request lines reach no handler: uvicorn's access log covers each
    request. An unhandled error's stack trace then goes to uvicorn's error log, as it would without this
    middleware.
    """

    @app.middleware("http")
    async def observe(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if REQUEST_ID.fullmatch(supplied) else uuid4().hex
        start = time.perf_counter()
        error: Exception | None = None
        try:
            response = await call_next(request)
        except Exception as exc:
            # Answered here rather than by Starlette's error handler, so the 500 carries the request ID too
            # and its log line holds both the ID and the stack trace.
            error = exc
            response = JSONResponse({"detail": "Internal Server Error"}, status_code=500)
        response.headers["X-Request-ID"] = request_id
        latency_ms = (time.perf_counter() - start) * 1000
        route = route_label(request.scope)
        status = response.status_code
        method = request.method if request.method in KNOWN_METHODS else "OTHER"
        metrics.observe(method, route, status, latency_ms)
        exc_info = (type(error), error, error.__traceback__) if error else None
        if exc_info and not json_logs:
            logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=exc_info)
        level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
        request_logger.log(
            level,
            "%s %s %d %.1f ms",
            request.method,
            request.url.path,
            status,
            latency_ms,
            exc_info=exc_info,
            extra={
                "fields": dict(
                    request_id=request_id,
                    method=request.method,
                    route=route,
                    path=request.url.path,
                    run_id=request.path_params.get("run_id"),
                    status=status,
                    latency_ms=round(latency_ms, 2),
                )
            },
        )
        return response
