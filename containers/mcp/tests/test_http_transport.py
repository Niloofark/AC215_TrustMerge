import asyncio
import socket
import threading
import time

import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from tests import fake_api
from trustmerge_mcp.server import build_server
from trustmerge_mcp.settings import Settings


def _port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            return server, thread
        time.sleep(0.01)
    raise AssertionError("server did not start")


def test_streamable_http_lists_three_tools_on_loopback():
    port = _port()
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


def test_four_http_sessions_allow_only_three_updates():
    fake_api.jobs.clear()
    fake_api.keys.clear()
    fake_api.SINGLE_DELAY_S = 0.15
    api_port, mcp_port = _port(), _port()
    api_server, api_thread = _serve(fake_api.app, api_port)
    mcp = build_server(Settings(api_url=f"http://127.0.0.1:{api_port}"))
    mcp_server, mcp_thread = _serve(mcp.streamable_http_app(), mcp_port)
    answers = []

    def call(index):
        async def run():
            async with streamablehttp_client(f"http://127.0.0.1:{mcp_port}/mcp") as streams:
                async with ClientSession(streams[0], streams[1]) as client:
                    await client.initialize()
                    return await client.call_tool(
                        "update_company", {"fields": {"name": f"Air Canada {index}"}}
                    )

        answers.append(asyncio.run(run()))

    threads = [threading.Thread(target=call, args=(i,)) for i in range(4)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        assert len(fake_api.jobs) == 3
        assert len(answers) == 4
        assert sum(answer.isError for answer in answers) == 1
    finally:
        fake_api.SINGLE_DELAY_S = 0.0
        api_server.should_exit = mcp_server.should_exit = True
        api_thread.join(timeout=2)
        mcp_thread.join(timeout=2)
