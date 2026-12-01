import asyncio

from mcp.shared.memory import create_connected_server_and_client_session

from trustmerge_mcp.server import CARD_URI, build_server
from trustmerge_mcp.settings import Settings


def test_sdk_lists_three_tools_with_schemas_and_ui_resource():
    async def check():
        async with create_connected_server_and_client_session(build_server(Settings())) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {"extract_company", "update_company", "get_update"}
            by_name = {tool.name: tool for tool in tools}
            assert by_name["extract_company"].inputSchema["properties"]["text"]["type"] == "string"
            assert by_name["update_company"].outputSchema
            assert by_name["get_update"].outputSchema
            assert by_name["extract_company"].meta["ui"]["resourceUri"] == CARD_URI
            assert by_name["update_company"].meta is None
            resource = (await client.read_resource(CARD_URI)).contents[0]
            assert resource.mimeType == "text/html;profile=mcp-app"
            assert "https://unpkg.com" in resource.text

    asyncio.run(check())
