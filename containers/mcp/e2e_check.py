"""Run the fake-only MCP stdio flow without Docker or an external model."""

import asyncio
import os
import socket
import sys
import threading
import time

import uvicorn
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tests import fake_api


def port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    value = sock.getsockname()[1]
    sock.close()
    return value


async def flow(api_port: int) -> None:
    env = {**os.environ, "TM_API_URL": f"http://127.0.0.1:{api_port}"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "trustmerge_mcp.server"], env=env)
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as client:
            await client.initialize()
            assert len((await client.list_tools()).tools) == 3
            extracted = await client.call_tool("extract_company", {"text": "Air Canada"})
            fields = extracted.structuredContent["fields"]
            values = {item["field"]: item.get("number") or item["value"] for item in fields}
            started = await client.call_tool(
                "update_company", {"fields": {"name": values["name"], "revenue": values["revenue"]}}
            )
            job_id = started.structuredContent["job_id"]
            await asyncio.sleep(fake_api.FAKE_QUEUED_S + fake_api.FAKE_RUNNING_S + 0.02)
            result = await client.call_tool("get_update", {"job_id": job_id, "wait_seconds": 0})
            assert result.structuredContent["finished"]
            print(f"fake MCP stdio flow passed: job={job_id}")


def main() -> None:
    fake_api.jobs.clear()
    fake_api.keys.clear()
    api_port = port()
    server = uvicorn.Server(uvicorn.Config(fake_api.app, host="127.0.0.1", port=api_port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        asyncio.run(flow(api_port))
    finally:
        server.should_exit = True
        thread.join(timeout=2)


if __name__ == "__main__":
    main()
