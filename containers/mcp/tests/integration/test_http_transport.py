import asyncio
import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from tests import fake_api
from trustmerge_mcp.server import build_server, main
from trustmerge_mcp.settings import Settings, load_settings

GOOGLE_AUTH = {
    "mcp_auth": "google",
    "mcp_audiences": ("https://mcp.example.com",),
    "mcp_allowed_principals": ("ada@example.com",),
}


def _fake_verify(token):
    if token != "good.token.sig":
        raise ValueError("Could not verify token signature.")
    return {
        "iss": "accounts.google.com",
        "aud": "https://mcp.example.com",
        "email": "ada@example.com",
        "email_verified": True,
    }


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


def test_streamable_http_checks_the_deployed_host_and_origin(monkeypatch):
    host = "trusted.run.app"
    origin = "https://client.example"
    monkeypatch.setenv("TM_MCP_ALLOWED_HOSTS", f" {host}, ")
    monkeypatch.setenv("TM_MCP_ALLOWED_ORIGINS", origin)
    monkeypatch.setenv("TM_MCP_AUTH", "google")
    monkeypatch.setenv("TM_MCP_AUDIENCES", "https://mcp.example.com")
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", "ada@example.com")
    port = _port()
    server, thread = _serve(
        build_server(load_settings(), verify_token=_fake_verify).streamable_http_app(), port
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            headers={"Authorization": "Bearer good.token.sig"},
            trust_env=False,
        ) as client:
            response = client.get("/mcp", headers={"Host": "other.run.app", "Accept": "text/event-stream"})
            assert response.status_code == 421
            headers = {"Host": host, "Origin": "https://other.example", "Accept": "text/event-stream"}
            assert client.get("/mcp", headers=headers).status_code == 403
            headers["Origin"] = origin
            headers["Accept"] = "application/json, text/event-stream"
            response = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "hostname-check", "version": "1"},
                    },
                },
            )
            assert response.status_code == 200
            assert response.json()["result"]["serverInfo"]["name"] == "TrustMerge"
    finally:
        server.should_exit = True
        thread.join(timeout=2)


def test_google_auth_guards_mcp_but_not_healthz():
    port = _port()
    mcp = build_server(
        Settings(http_allowed_hosts=("mcp.example.com",), **GOOGLE_AUTH), verify_token=_fake_verify
    )
    server, thread = _serve(mcp.streamable_http_app(), port)
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "auth-check", "version": "1"},
        },
    }
    headers = {"Host": "mcp.example.com", "Accept": "application/json, text/event-stream"}
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            health = client.get("/healthz", headers={"Host": "10.78.0.5:8080"})
            assert (health.status_code, health.text) == (200, "ok")
            response = client.post("/mcp", headers=headers, json=initialize)
            assert (response.status_code, response.json()) == (401, {"error": "unauthorized"})
            bad_host = client.post("/mcp", headers={**headers, "Host": "other.example.com"}, json=initialize)
            assert bad_host.status_code == 401
            bad = client.post(
                "/mcp", headers={**headers, "Authorization": "Bearer forged.token.sig"}, json=initialize
            )
            assert bad.status_code == 401
            good = client.post(
                "/mcp", headers={**headers, "Authorization": "Bearer good.token.sig"}, json=initialize
            )
            assert good.status_code == 200
            assert good.json()["result"]["serverInfo"]["name"] == "TrustMerge"
    finally:
        server.should_exit = True
        thread.join(timeout=2)


def test_local_http_serves_healthz_without_auth():
    port = _port()
    server, thread = _serve(build_server(Settings()).streamable_http_app(), port)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            assert client.get("/healthz").status_code == 200
    finally:
        server.should_exit = True
        thread.join(timeout=2)


def test_http_main_uses_cloud_run_port(monkeypatch):
    calls = []
    server_type = type(build_server(Settings()))

    def record_run(server, transport):
        calls.append((transport, server.settings.host, server.settings.port))

    monkeypatch.setattr(server_type, "run", record_run)
    monkeypatch.setenv("PORT", "8080")
    monkeypatch.setenv("TM_MCP_AUTH", "google")
    monkeypatch.setenv("TM_MCP_AUDIENCES", "https://mcp.example.com")
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", "ada@example.com")
    args = ["trustmerge-mcp", "--transport", "streamable-http", "--host", "0.0.0.0"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    monkeypatch.setattr(sys, "argv", [*args, "--port", "8765"])
    main()
    assert calls == [("streamable-http", "0.0.0.0", 8080), ("streamable-http", "0.0.0.0", 8765)]


def test_http_main_binds_to_the_pod_ip(monkeypatch):
    calls = []
    server_type = type(build_server(Settings()))
    monkeypatch.setattr(server_type, "run", lambda server, transport: calls.append(server.settings.host))
    monkeypatch.setenv("TM_MCP_HOST", "10.78.0.5")
    monkeypatch.setenv("TM_MCP_AUTH", "google")
    monkeypatch.setenv("TM_MCP_AUDIENCES", "https://mcp.example.com")
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", "ada@example.com")
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp", "--transport", "streamable-http"])
    main()
    assert calls == ["10.78.0.5"]


@pytest.mark.parametrize("host", ["0.0.0.0", "10.78.0.5", "::", "mcp.example.com"])
def test_http_main_refuses_a_public_bind_without_auth(monkeypatch, host, capsys):
    calls = []
    monkeypatch.setattr(type(build_server(Settings())), "run", lambda s, transport: calls.append(transport))
    monkeypatch.delenv("TM_MCP_AUTH", raising=False)
    monkeypatch.delenv("TM_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp", "--transport", "streamable-http", "--host", host])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 2
    assert "needs TM_MCP_AUTH=google" in capsys.readouterr().err
    assert not calls


@pytest.mark.parametrize(
    ("transport", "host"),
    [
        ("streamable-http", "127.0.0.1"),
        ("streamable-http", "localhost"),
        ("streamable-http", "::1"),
        ("stdio", "0.0.0.0"),
    ],
)
def test_http_main_allows_a_loopback_bind_without_auth(monkeypatch, transport, host):
    calls = []
    monkeypatch.setattr(type(build_server(Settings())), "run", lambda s, transport: calls.append(transport))
    monkeypatch.delenv("TM_MCP_AUTH", raising=False)
    monkeypatch.delenv("TM_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp", "--transport", transport, "--host", host])
    main()
    assert calls == [transport]


@pytest.mark.parametrize(
    "env",
    [
        {"TM_MCP_AUTH": "iap"},
        {"TM_MCP_AUTH": "google"},
        {"TM_MCP_ALLOWED_HOSTS": "mcp.example.com"},
        {
            "TM_MCP_AUTH": "google",
            "TM_MCP_AUDIENCES": "a",
            "TM_MCP_ALLOWED_PRINCIPALS": "user:ada@example.com",
        },
    ],
    ids=["unknown-mode", "google-without-lists", "public-host", "iam-prefix"],
)
def test_stdio_ignores_http_only_settings(monkeypatch, env, capsys):
    calls = []
    monkeypatch.setattr(type(build_server(Settings())), "run", lambda s, transport: calls.append(transport))
    for name in ("TM_MCP_AUTH", "TM_MCP_AUDIENCES", "TM_MCP_ALLOWED_PRINCIPALS", "TM_MCP_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp"])
    main()
    assert calls == ["stdio"]
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp", "--transport", "streamable-http"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 2
    assert "Traceback" not in capsys.readouterr().err


def test_settings_errors_exit_cleanly(monkeypatch, capsys):
    monkeypatch.setenv("TM_API_CLOUD_RUN_AUDIENCE", "http://api.example.com")
    monkeypatch.setattr(sys, "argv", ["trustmerge-mcp"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "error: TM_API_CLOUD_RUN_AUDIENCE must be an HTTPS service origin" in err
    assert "Traceback" not in err


@pytest.mark.parametrize(
    "settings",
    [
        Settings(mcp_auth="iap"),
        Settings(http_allowed_hosts=("mcp.example.com",)),
        Settings(mcp_auth="google"),
    ],
    ids=["unknown-mode", "public-host", "google-without-lists"],
)
def test_http_app_refuses_unsafe_settings(settings):
    with pytest.raises(ValueError):
        build_server(settings).streamable_http_app()
