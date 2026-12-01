import asyncio
import socket
import threading
import time

import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from trustmerge_mcp.server import build_server
from trustmerge_mcp.settings import Settings


def test_streamable_http_lists_three_tools_on_loopback():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = build_server(Settings())
    uvicorn_server = uvicorn.Server(
        uvicorn.Config(server.streamable_http_app(), host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=uvicorn_server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if uvicorn_server.started:
            break
        time.sleep(0.01)

    async def list_tools():
        async with streamablehttp_client(f"http://127.0.0.1:{port}/mcp") as streams:
            async with ClientSession(streams[0], streams[1]) as client:
                await client.initialize()
                return await client.list_tools()

    try:
        result = asyncio.run(list_tools())
        assert {tool.name for tool in result.tools} == {"extract_company", "update_company", "get_update"}
    finally:
        uvicorn_server.should_exit = True
        thread.join(timeout=2)
