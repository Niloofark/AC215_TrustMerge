import asyncio
import time

import httpx

from tests import fake_api
from trustmerge_mcp.models import CompanyFields
from trustmerge_mcp.server import build_server
from trustmerge_mcp.settings import Settings


def test_fake_api_drives_extract_update_and_final_record():
    fake_api.jobs.clear()
    fake_api.keys.clear()
    transport = httpx.ASGITransport(app=fake_api.app)
    server = build_server(Settings(api_url="http://fake"), transport=transport)
    extract = server._tool_manager._tools["extract_company"].fn
    update = server._tool_manager._tools["update_company"].fn
    status = server._tool_manager._tools["get_update"].fn
    result = asyncio.run(extract("Air Canada"))
    assert result.model == "fake-air-canada"
    fields = {item.field: item.number or item.value for item in result.fields}
    started = asyncio.run(update(CompanyFields(name=fields["name"], revenue=fields["revenue"])))
    assert started.state == "queued"
    time.sleep(fake_api.FAKE_QUEUED_S + fake_api.FAKE_RUNNING_S + 0.02)
    final = asyncio.run(status(started.job_id, 0))
    assert final.finished and final.record and final.record.conflicts == ["revenue"]
