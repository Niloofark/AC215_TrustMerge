"""Exercise the deployed MCP transport inside the saved runtime image."""

import asyncio
import socket
import subprocess
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def smoke():
    async with streamablehttp_client("http://127.0.0.1:8765/mcp") as streams:
        async with ClientSession(streams[0], streams[1]) as client:
            await client.initialize()
            tools = await client.list_tools()
            assert {tool.name for tool in tools.tools} == {
                "extract_company",
                "update_company",
                "get_update",
            }
            card = await client.read_resource("ui://trustmerge/company-card.html")
            assert card.contents and "company" in card.contents[0].text.lower()


if __name__ == "__main__":
    with subprocess.Popen(
        ["trustmerge-mcp", "--transport", "streamable-http", "--port", "8765"]
    ) as server:
        try:
            for _ in range(100):
                assert server.poll() is None, "MCP exited before it started"
                try:
                    with socket.create_connection(("127.0.0.1", 8765), timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("MCP did not start")
            asyncio.run(asyncio.wait_for(smoke(), timeout=15))
        finally:
            server.terminate()
