import asyncio

from mcp.shared.memory import create_connected_server_and_client_session

from trustmerge_mcp.models import JOB_ID, SOURCE_NAME
from trustmerge_mcp.server import CARD_URI, build_server
from trustmerge_mcp.settings import Settings


def test_sdk_links_the_company_card_to_extract_and_status_by_default():
    async def check():
        async with create_connected_server_and_client_session(build_server(Settings())) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {"extract_company", "update_company", "get_update"}
            by_name = {tool.name: tool for tool in tools}
            text = by_name["extract_company"].inputSchema["properties"]["text"]
            assert (text["type"], text["minLength"], text["maxLength"]) == ("string", 1, 20_000)
            update = by_name["update_company"].inputSchema
            source_name = update["properties"]["source_name"]
            assert (source_name["pattern"], source_name["maxLength"]) == (SOURCE_NAME, 40)
            fields = update["$defs"]["CompanyFields"]
            assert "id" not in fields["properties"]
            assert fields["additionalProperties"] is False
            status = by_name["get_update"]
            assert status.description == (
                "Get a TrustMerge update's status. Waits up to wait_seconds for it to finish. "
                "When it succeeded, returns the company's fused record: "
                "each value with its confidence, status, conflict flag and every source's value."
            )
            assert status.inputSchema["properties"]["job_id"]["pattern"] == JOB_ID
            wait = status.inputSchema["properties"]["wait_seconds"]
            assert (wait["minimum"], wait["maximum"]) == (0, 50)
            assert by_name["update_company"].outputSchema
            assert by_name["get_update"].outputSchema
            assert by_name["update_company"].meta is None
            for name in ("extract_company", "get_update"):
                assert by_name[name].meta["ui"]["resourceUri"] == CARD_URI
            resource = (await client.read_resource(CARD_URI)).contents[0]
            assert resource.mimeType == "text/html;profile=mcp-app"
            assert "https://unpkg.com" in resource.text

    asyncio.run(check())
