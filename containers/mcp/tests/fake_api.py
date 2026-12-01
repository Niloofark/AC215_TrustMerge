"""Small deterministic API for the MCP card and scripted demo."""

import asyncio
import hashlib
import logging
import time

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

logger = logging.getLogger("trustmerge_mcp.fake_api")
FAKE_QUEUED_S = 0.1
FAKE_RUNNING_S = 0.1
SINGLE_DELAY_S = 0.0
jobs: dict[str, dict] = {}
keys: dict[str, str] = {}
FIELDS = [
    {"field": "name", "value": "Air Canada", "quote": "Air Canada", "number": None},
    {"field": "founded", "value": "1937", "quote": "founded in 1937", "number": None},
    {
        "field": "revenue",
        "value": "US$16.1 billion",
        "quote": "revenue of US$16.1 billion",
        "number": "16100000000",
    },
]


def _status(job: dict) -> dict:
    elapsed = time.monotonic() - job["created"]
    state, stage = ("queued", "queued") if elapsed < FAKE_QUEUED_S else ("running", "matching")
    if elapsed >= FAKE_QUEUED_S + FAKE_RUNNING_S:
        state, stage = "succeeded", "done"
    return {**job, "state": state, "stage": stage, "run_id": "fake-run" if state == "succeeded" else None}


async def extract(request: Request) -> JSONResponse:
    return JSONResponse(
        {"fields": FIELDS, "dropped": [], "model": "fake-air-canada", "suggested_id": "web-0123456789"}
    )


async def single(request: Request) -> JSONResponse:
    logger.info("POST /api/jobs/single")
    body, key = await request.json(), request.headers["Idempotency-Key"]
    if SINGLE_DELAY_S:
        await asyncio.sleep(SINGLE_DELAY_S)
    if key in keys:
        return JSONResponse(_status(jobs[keys[key]]))
    job_id = hashlib.sha256(key.encode()).hexdigest()[:16]
    job = {
        "job_id": job_id,
        "input_kind": "single",
        "source_name": body["source_name"],
        "created": time.monotonic(),
        "retry_of": None,
    }
    jobs[job_id], keys[key] = job, job_id
    return JSONResponse(_status(job), status_code=201)


async def retry(request: Request) -> JSONResponse:
    root, key = request.path_params["job_id"], request.headers["Idempotency-Key"]
    if root not in jobs:
        return JSONResponse({"detail": {"code": "job_not_found", "message": "No such job."}}, status_code=404)
    if key in keys:
        return JSONResponse(_status(jobs[keys[key]]))
    child = hashlib.sha256(key.encode()).hexdigest()[:16]
    jobs[child] = {**jobs[root], "job_id": child, "created": time.monotonic(), "retry_of": root}
    keys[key] = child
    return JSONResponse(_status(jobs[child]), status_code=201)


async def get_job(request: Request) -> JSONResponse:
    job_id = request.path_params["job_id"]
    logger.info("GET /api/jobs/%s", job_id)
    if job_id not in jobs:
        return JSONResponse({"detail": {"code": "job_not_found", "message": "No such job."}}, status_code=404)
    return JSONResponse(_status(jobs[job_id]))


async def entity(request: Request) -> JSONResponse:
    run_id, record_id = request.path_params["run_id"], request.query_params["record_id"]
    logger.info("GET /api/runs/%s/entity", run_id)
    if run_id != "fake-run":
        return JSONResponse({"detail": {"code": "job_not_found", "message": "No such run."}}, status_code=404)
    return JSONResponse(
        {
            "run_id": run_id,
            "record_id": record_id,
            "entity_key": "fake-key",
            "cluster_id": "fake-cluster",
            "name": "Air Canada",
            "sources": ["web_text", "forbes"],
            "record_ids": [record_id],
            "threshold": 0.8,
            "values": [
                {
                    "attribute": "revenue",
                    "value": "16100000000",
                    "status": "accepted",
                    "confidence": 0.9,
                    "conflict": True,
                    "candidates": [
                        {"source": "web_text", "record_id": record_id, "value": "16100000000", "score": 1.0}
                    ],
                }
            ],
        }
    )


app = Starlette(
    routes=[
        Route("/api/extract", extract, methods=["POST"]),
        Route("/api/jobs/single", single, methods=["POST"]),
        Route("/api/jobs/{job_id}/retry", retry, methods=["POST"]),
        Route("/api/jobs/{job_id}", get_job, methods=["GET"]),
        Route("/api/runs/{run_id}/entity", entity, methods=["GET"]),
    ]
)
