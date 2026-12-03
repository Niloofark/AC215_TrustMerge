import asyncio
import logging

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from trustmerge_mcp.server import build_server
from trustmerge_mcp.settings import Settings


def test_key_and_pasted_text_do_not_reach_error_or_log(caplog):
    canary = "canary-private-text"

    def handler(request):
        assert request.headers["X-API-Key"] == "canary-secret"
        return httpx.Response(500, content=canary)

    server = build_server(Settings(api_key="canary-secret"), httpx.MockTransport(handler))
    extract = server._tool_manager._tools["extract_company"].fn
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ToolError) as error:
        asyncio.run(extract(canary))
    text = str(error.value) + " ".join(record.message for record in caplog.records)
    assert "canary" not in text


def test_bad_job_id_is_refused_before_http():
    server = build_server(Settings(), httpx.MockTransport(lambda request: pytest.fail("called API")))
    status = server._tool_manager._tools["get_update"].fn
    with pytest.raises(ToolError, match="request_invalid"):
        asyncio.run(status("../runs", 0))
