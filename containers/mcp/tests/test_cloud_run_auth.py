import asyncio
import base64
import json
import time

import httpx
import pytest

from trustmerge_mcp.api_client import ApiClient, CloudRunIdentityToken
from trustmerge_mcp.settings import load_settings


def _jwt(expiry: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": expiry}).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


def test_cloud_run_token_is_separate_from_api_key_and_reused():
    fetched = []
    requests = []

    def fetch(audience):
        fetched.append(audience)
        time.sleep(0.02)
        return _jwt(int(time.time()) + 3600)

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={})

    token = CloudRunIdentityToken("https://api.run.app", fetch)
    client = ApiClient("https://api.run.app", "api-secret", httpx.MockTransport(handler), token)

    async def call_twice():
        await asyncio.gather(client.request("GET", "/api/health"), client.request("GET", "/api/health"))

    asyncio.run(call_twice())
    assert fetched == ["https://api.run.app"]
    assert all(request.headers["Authorization"] == f"Bearer {token._token}" for request in requests)
    assert all(request.headers["X-API-Key"] == "api-secret" for request in requests)


@pytest.mark.parametrize(
    ("api_url", "audience"),
    [
        ("https://api.run.app", "http://api.run.app"),
        ("https://api.run.app", "https://other.run.app"),
        ("https://api.run.app/v1", "https://api.run.app/path"),
    ],
)
def test_cloud_run_audience_must_be_the_api_https_origin(monkeypatch, api_url, audience):
    monkeypatch.setenv("TM_API_URL", api_url)
    monkeypatch.setenv("TM_API_CLOUD_RUN_AUDIENCE", audience)
    with pytest.raises(ValueError, match="TM_API_CLOUD_RUN_AUDIENCE"):
        load_settings()


def test_cloud_run_audience_accepts_exact_api_origin(monkeypatch):
    monkeypatch.setenv("TM_API_URL", "https://api.run.app/api")
    monkeypatch.setenv("TM_API_CLOUD_RUN_AUDIENCE", "https://api.run.app/")
    assert load_settings().api_cloud_run_audience == "https://api.run.app"
