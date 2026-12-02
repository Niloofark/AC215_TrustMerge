import asyncio
import threading

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from trustmerge_mcp.models import CompanyFields
from trustmerge_mcp.server import _plain_number, build_server
from trustmerge_mcp.settings import Settings


def _job(request: httpx.Request) -> httpx.Response:
    return httpx.Response(201, json={"job_id": "0123456789abcdef", "state": "queued", "stage": "queued"})


def _update(server):
    return server._tool_manager._tools["update_company"].fn


def test_update_uses_stable_idempotency_key_and_plain_numbers():
    keys = []
    bodies = []

    def handler(request):
        keys.append(request.headers["Idempotency-Key"])
        bodies.append(request.content)
        return _job(request)

    server = build_server(Settings(), httpx.MockTransport(handler))
    update = _update(server)
    fields = CompanyFields(
        name="Air Canada",
        city="\u2067Montreal\u2069",
        assets=" 2,100,000,000 ",
        revenue=" ",
    )
    first = asyncio.run(update(fields))
    asyncio.run(update(fields))
    assert first.record_id == "web_text:entry-01234567"
    assert keys[0] == keys[1]
    assert keys[0].startswith("mcp-") and len(keys[0]) == 52
    assert b'"assets":"2,100,000,000"' in bodies[0]
    assert b'"city":"Montreal"' in bodies[0]
    assert b'"revenue"' not in bodies[0]


def test_update_omits_review_link_when_app_url_is_deliberately_empty():
    update = _update(build_server(Settings(app_url=""), httpx.MockTransport(_job)))
    result = asyncio.run(update(CompanyFields(name="Air Canada")))
    assert result.job_url is None


def test_update_rejects_bad_numbers_without_a_request():
    called = False

    def handler(request):
        nonlocal called
        called = True
        return _job(request)

    update = _update(build_server(Settings(), httpx.MockTransport(handler)))
    with pytest.raises(ToolError, match="not_a_plain_number"):
        asyncio.run(update(CompanyFields(name="Air Canada", assets="$2.1 billion")))
    assert not called


@pytest.mark.parametrize("name", ["   ", " \u200b\ufeff ", "\u200c\u200d"])
def test_update_rejects_an_empty_name_before_calling_the_api(name):
    requests = []

    def handler(request):
        requests.append(request)
        return _job(request)

    async def call():
        server = build_server(Settings(), httpx.MockTransport(handler))
        async with create_connected_server_and_client_session(server) as client:
            reply = await client.call_tool("update_company", {"fields": {"name": name}})
        assert reply.isError
        assert not requests

    asyncio.run(call())


def test_company_name_keeps_joiners_that_are_part_of_its_spelling():
    name = "شرکت\u200cنمون\u0647"
    assert CompanyFields(name=f"\u202e{name}\u200b").name == name
    assert CompanyFields(name="\u202eAir Canada\u200b").name == "Air Canada"
    assert CompanyFields(name="\u061c\u2067Air Canada\u2069").name == "Air Canada"


def test_plain_number_strips_amount_whitespace_and_rejects_blank():
    assert _plain_number(" 2,100,000,000 ")
    assert not _plain_number("   ")


def test_failed_replay_retries_and_keeps_the_root_record_id():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/api/jobs/single":
            return httpx.Response(
                200, json={"job_id": "0123456789abcdef", "state": "failed", "stage": "done"}
            )
        return httpx.Response(201, json={"job_id": "fedcba9876543210", "state": "queued", "stage": "queued"})

    update = _update(build_server(Settings(), httpx.MockTransport(handler)))
    result = asyncio.run(update(CompanyFields(name="Air Canada")))
    assert calls == ["/api/jobs/single", "/api/jobs/0123456789abcdef/retry"]
    assert result.retry_of == "0123456789abcdef"
    assert result.record_id == "web_text:entry-01234567"


def test_failed_replay_stops_after_three_retry_attempts():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        job_id = f"{len(calls):016x}"
        return httpx.Response(200, json={"job_id": job_id, "state": "failed", "stage": "done"})

    update = _update(build_server(Settings(), httpx.MockTransport(handler)))
    result = asyncio.run(update(CompanyFields(name="Air Canada")))
    assert len(calls) == 4
    assert result.job_id == "0000000000000004"
    assert result.retry_of == "0000000000000003"


@pytest.mark.parametrize(
    ("status_code", "detail", "expected"),
    [
        (404, "not found", "record_not_found: The fused record for this job was not found"),
        (403, "private", "api_error: The TrustMerge API answered HTTP 403"),
        (500, {"code": ["private"], "message": "private"}, "api_error: The TrustMerge API answered HTTP 500"),
    ],
)
def test_entity_error_keeps_its_status(status_code, detail, expected):
    job = {
        "job_id": "0123456789abcdef",
        "input_kind": "single",
        "source_name": "web_text",
        "state": "succeeded",
        "stage": "done",
        "run_id": "run",
        "retry_of": None,
    }

    def handler(request):
        if request.url.path == "/api/jobs/0123456789abcdef":
            return httpx.Response(200, json=job)
        return httpx.Response(status_code, json={"detail": detail})

    status = build_server(Settings(), httpx.MockTransport(handler))._tool_manager._tools["get_update"].fn
    with pytest.raises(ToolError, match=expected):
        asyncio.run(status("0123456789abcdef", 0))


def test_retry_root_cycle_is_a_safe_tool_error():
    first = {
        "job_id": "0123456789abcdef",
        "input_kind": "single",
        "source_name": "web_text",
        "state": "succeeded",
        "stage": "done",
        "run_id": "run",
        "retry_of": "fedcba9876543210",
    }
    second = {**first, "job_id": "fedcba9876543210", "retry_of": "0123456789abcdef"}

    def handler(request):
        return httpx.Response(200, json=first if request.url.path.endswith(first["job_id"]) else second)

    status = build_server(Settings(), httpx.MockTransport(handler))._tool_manager._tools["get_update"].fn
    with pytest.raises(ToolError, match="record_not_found: This job's retry chain is not valid"):
        asyncio.run(status(first["job_id"], 0))


@pytest.mark.parametrize("edges", [5, 6])
def test_retry_root_depth_limit(edges):
    ids = [f"{index + 1:08x}01234567" for index in range(edges + 1)]
    record_id = f"web_text:entry-{ids[-1][:8]}"
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.startswith("/api/jobs/"):
            job_id = request.url.path.rsplit("/", 1)[1]
            index = ids.index(job_id)
            return httpx.Response(
                200,
                json={
                    "job_id": job_id,
                    "input_kind": "single",
                    "source_name": "web_text",
                    "state": "succeeded",
                    "stage": "done",
                    "run_id": "run",
                    "retry_of": ids[index + 1] if index < edges else None,
                },
            )
        assert request.url.path == "/api/runs/run/entity"
        assert request.url.params["record_id"] == record_id
        return httpx.Response(
            200,
            json={
                "run_id": "run",
                "record_id": record_id,
                "cluster_id": "company",
                "name": "Air Canada",
                "sources": ["web_text"],
                "values": [],
            },
        )

    status = build_server(Settings(), httpx.MockTransport(handler))._tool_manager._tools["get_update"].fn
    if edges == 5:
        result = asyncio.run(status(ids[0], 0))
        assert result.record.record_id == record_id
        assert paths[-1] == "/api/runs/run/entity"
    else:
        with pytest.raises(ToolError, match="record_not_found: This job's retry chain is too long"):
            asyncio.run(status(ids[0], 0))
        assert paths == [f"/api/jobs/{job_id}" for job_id in ids[:6]]


def test_rate_limit_is_atomic_for_four_concurrent_updates():
    calls, release, answers = [], threading.Event(), []

    def handler(request):
        calls.append(request)
        release.wait(timeout=1)
        return _job(request)

    update = _update(build_server(Settings(), httpx.MockTransport(handler), clock=lambda: 0.0))

    def one(index):
        try:
            answers.append(asyncio.run(update(CompanyFields(name=f"Air Canada {index}"))))
        except ToolError as error:
            answers.append(error)

    threads = [threading.Thread(target=one, args=(index,)) for index in range(4)]
    for thread in threads:
        thread.start()
    for _ in range(100):
        if len(calls) == 3:
            break
        threading.Event().wait(0.01)
    release.set()
    for thread in threads:
        thread.join(timeout=1)
    assert len(calls) == 3
    assert sum(isinstance(answer, ToolError) for answer in answers) == 1
