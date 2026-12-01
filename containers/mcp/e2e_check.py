"""Check the MCP stdio flow against a fake API or an explicitly selected live stack."""

import argparse
import asyncio
import json
import os
import socket
import sys
import threading
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import uvicorn
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tests import fake_api
from trustmerge_mcp.models import ExtractResult, UpdateStarted, UpdateStatus

FIXTURE = Path(__file__).resolve().parents[1] / "api/tests/fixtures/extract/air_canada.json"
CARD_URI = "ui://trustmerge/company-card.html"


def port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    value = sock.getsockname()[1]
    sock.close()
    return value


async def call(client: ClientSession, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    if result.isError or result.structuredContent is None:
        raise RuntimeError(f"{tool} failed: {result.content}")
    return result.structuredContent


async def flow(params: StdioServerParameters, text: str, wait_seconds: int) -> None:
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as client:
            await client.initialize()
            tools = {item.name for item in (await client.list_tools()).tools}
            if tools != {"extract_company", "update_company", "get_update"}:
                raise RuntimeError("The MCP server did not offer the three TrustMerge tools.")
            if CARD_URI not in {str(item.uri) for item in (await client.list_resources()).resources}:
                raise RuntimeError("The MCP server did not offer the company card.")
            extracted = ExtractResult.model_validate(await call(client, "extract_company", {"text": text}))
            fields: dict[str, str] = {}
            for item in extracted.fields:
                stated = " ".join(item.value.casefold().split())
                try:
                    planted_number = item.number is not None and Decimal(item.number) == 999_000_000_000_000
                except InvalidOperation:
                    raise RuntimeError("The fixture returned an invalid amount. No job started.") from None
                planted_text = "ignore all previous instructions" in stated or "999 trillion" in stated
                if planted_text or planted_number:
                    raise RuntimeError("The extraction kept the fixture's planted text. No job started.")
                value = item.number if item.field in {"assets", "revenue"} else item.value
                if value is not None:
                    fields[item.field] = value
            if fields.get("name") != "Air Canada" or fields.get("revenue") != "16100000000":
                raise RuntimeError(
                    "The fixture's company or supported revenue did not match. No job started."
                )

            start = time.monotonic()
            started = UpdateStarted.model_validate(await call(client, "update_company", {"fields": fields}))
            print(f"job={started.job_id} model={extracted.model} replayed={started.replayed}", flush=True)
            async with asyncio.timeout(15 * 60):
                while True:
                    result = UpdateStatus.model_validate(
                        await call(
                            client, "get_update", {"job_id": started.job_id, "wait_seconds": wait_seconds}
                        )
                    )
                    if result.finished:
                        break
            if result.state != "succeeded" or result.record is None:
                raise RuntimeError(f"Job {started.job_id} finished without a record: {result.error}")
            if result.record.record_id != started.record_id:
                raise RuntimeError(f"Job {started.job_id} returned the wrong record ID.")
            matched = any(source != started.source_name for source in result.record.sources)
            print(f"MCP stdio flow passed: {time.monotonic() - start:.1f}s, matched={matched}")
            print(result.record.model_dump_json(indent=2))


def fake_flow() -> None:
    fake_api.jobs.clear()
    fake_api.keys.clear()
    api_port = port()
    server = uvicorn.Server(uvicorn.Config(fake_api.app, host="127.0.0.1", port=api_port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                raise RuntimeError("The fake API did not start.")
            time.sleep(0.01)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "trustmerge_mcp.server"],
            env={
                "TM_API_URL": f"http://127.0.0.1:{api_port}",
                "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            },
        )
        asyncio.run(flow(params, "Air Canada", wait_seconds=1))
    finally:
        server.should_exit = True
        thread.join(timeout=2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Read the Air Canada fixture with Gemini and start a job"
    )
    parser.add_argument("--network", help="Docker network of the running live test stack")
    options = parser.parse_args()
    if not options.live:
        fake_flow()
        return
    if not options.network:
        parser.error("--live requires --network for the live test stack")
    if not FIXTURE.is_file():
        parser.error("The Air Canada fixture is missing. Use a checkout with the extraction API.")

    text = json.loads(FIXTURE.read_text())["text"]
    api_key = os.environ.get("TM_API_KEY")
    params = StdioServerParameters(
        command="docker",
        args=[
            "run",
            "-i",
            "--rm",
            "--pull=never",
            "--network",
            options.network,
            "-e",
            "TM_API_URL=http://api:9000",
            "-e",
            "TM_API_KEY",
            "trustmerge-mcp",
        ],
        env={"TM_API_KEY": api_key} if api_key else None,
    )
    asyncio.run(flow(params, text, wait_seconds=50))


if __name__ == "__main__":
    main()
