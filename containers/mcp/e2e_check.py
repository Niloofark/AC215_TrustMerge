"""Run the fake-only MCP flow without Docker or an external model."""

import asyncio

import httpx

from tests import fake_api
from trustmerge_mcp.models import CompanyFields
from trustmerge_mcp.server import build_server
from trustmerge_mcp.settings import Settings


async def main() -> None:
    fake_api.jobs.clear()
    fake_api.keys.clear()
    server = build_server(Settings(api_url="http://fake"), httpx.ASGITransport(app=fake_api.app))
    tools = server._tool_manager._tools
    extracted = await tools["extract_company"].fn("Air Canada")
    values = {value.field: value.number or value.value for value in extracted.fields}
    started = await tools["update_company"].fn(CompanyFields(name=values["name"], revenue=values["revenue"]))
    await asyncio.sleep(fake_api.FAKE_QUEUED_S + fake_api.FAKE_RUNNING_S + 0.02)
    result = await tools["get_update"].fn(started.job_id, 0)
    assert result.finished and result.record
    print(f"fake MCP flow passed: job={started.job_id} record={result.record.record_id}")


if __name__ == "__main__":
    asyncio.run(main())
