import asyncio
import inspect
import json
import logging
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pydantic import BaseModel

from trustmerge_api.config import load_settings
from trustmerge_api.extract.routes import ExtractBodyMiddleware, build_extract_router
from trustmerge_api.extract.service import ModelReply
from trustmerge_api.main import create_app


class FakeExtractor:
    def generate(self, text):
        return ModelReply(
            '{"items":[{"field":"name","value":"Acme","quote":"Acme"}]}', "fake", thought_tokens=3
        )


def test_extract_is_off_by_default(settings):
    client = TestClient(create_app(settings, extractor=FakeExtractor()))
    response = client.post("/api/extract", json={"text": "Acme"})
    assert (response.status_code, response.json()["detail"]["code"]) == (503, "extract_disabled")


def test_extract_uses_fake_and_returns_evidence(settings):
    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=FakeExtractor()))
    response = client.post("/api/extract", json={"text": "Acme"})
    assert response.status_code == 200
    assert response.json()["fields"][0]["quote"] == "Acme"


def test_extract_rejects_blank_text(settings):
    client = TestClient(create_app(settings, extractor=FakeExtractor()))
    response = client.post("/api/extract", json={"text": " "})
    assert (response.status_code, response.json()["detail"]["code"]) == (422, "request_invalid")


def test_extract_rejects_large_text_and_wrong_media_type(settings):
    client = TestClient(create_app(settings, extractor=FakeExtractor()))
    too_long = client.post("/api/extract", json={"text": "a" * 20_001})
    wrong_type = client.post(
        "/api/extract", content='{"text":"Acme"}', headers={"Content-Type": "text/plain"}
    )
    assert (too_long.status_code, too_long.json()["detail"]["code"]) == (413, "text_too_long")
    assert (wrong_type.status_code, wrong_type.json()["detail"]["code"]) == (422, "request_invalid")


@pytest.mark.parametrize(
    ("content", "content_type", "expected"),
    [
        pytest.param("x" * 262_145, "application/json", 413, id="raw-size"),
        pytest.param('{"text":"Acme"}', "text/plain", 422, id="media-type"),
        pytest.param(json.dumps({"text": "a" * 20_001}), "application/json", 413, id="text-size"),
    ],
)
def test_api_key_runs_before_extract_body_checks(settings, content, content_type, expected):
    client = TestClient(create_app(replace(settings, api_key="key"), extractor=FakeExtractor()))
    headers = {"Content-Type": content_type}
    assert client.post("/api/extract", content=content, headers=headers).status_code == 401
    headers["X-API-Key"] = "key"
    assert client.post("/api/extract", content=content, headers=headers).status_code == expected


@pytest.mark.parametrize(
    ("length", "status", "code"),
    [
        (None, 422, "request_invalid"),
        (b"bad", 422, "request_invalid"),
        (b"\xb2", 422, "request_invalid"),
        (b"262145", 413, "text_too_long"),
        (b"9" * 5_000, 413, "text_too_long"),
    ],
)
def test_extract_rejects_bad_lengths_before_reading_body(length, status, code):
    async def app(scope, receive, send):
        raise AssertionError("Bad request reached the app")

    async def receive():
        raise AssertionError("Bad request body was read")

    messages = []

    async def send(message):
        messages.append(message)

    headers = [(b"content-type", b"application/json")]
    if length is not None:
        headers.append((b"content-length", length))
    scope = {"type": "http", "method": "POST", "path": "/api/extract", "headers": headers}
    asyncio.run(ExtractBodyMiddleware(app)(scope, receive, send))
    assert messages[0]["status"] == status
    assert json.loads(messages[1]["body"])["detail"]["code"] == code


def test_extract_credentials_edge_cases(settings, monkeypatch, tmp_path):
    client = TestClient(create_app(replace(settings, extract_enabled=True)))
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    missing = client.post("/api/extract", json={"text": "Acme"})
    assert (missing.status_code, missing.json()["detail"]["code"]) == (503, "extract_unavailable")
    path = tmp_path / "key.json"
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(path))
    for content in ("{", "[]", "null", '{"type":"user"}', '{"placeholder":true}'):
        path.write_text(content)
        assert client.get("/api/capabilities").json()["extract"]["available"] is False
        response = client.post("/api/extract", json={"text": "Acme"})
        assert (response.status_code, response.json()["detail"]["code"]) == (503, "extract_unavailable")
    path.write_text('{"type":"service_account"}')
    assert client.get("/api/capabilities").json()["extract"]["available"] is True


def test_extract_adc_is_available_without_a_key_file(settings, monkeypatch):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    client = TestClient(create_app(replace(settings, extract_enabled=True, extract_auth="adc")))
    assert client.get("/api/capabilities").json()["extract"]["available"] is True


def test_bad_model_envelope_is_safe_and_logs_no_text(settings, caplog):
    class Bad:
        def generate(self, text):
            return ModelReply("[]", "fake")

    caplog.set_level(logging.INFO)
    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=Bad()))
    response = client.post("/api/extract", json={"text": "canary secret"})
    assert (response.status_code, response.json()["detail"]["code"]) == (502, "extract_failed")
    assert "canary secret" not in caplog.text
    assert "canary secret" not in response.text


def test_extract_hides_validation_input_from_logs_and_error(settings, monkeypatch, caplog):
    class Validate(BaseModel):
        count: int

    def fail_validation(text, model_reply):
        Validate.model_validate({"count": text})

    caplog.set_level(logging.INFO, logger="trustmerge.api.extract")
    monkeypatch.setattr("trustmerge_api.extract.routes.read_company", fail_validation)
    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=FakeExtractor()))
    canary = "never-log-this-validation-input"
    response = client.post("/api/extract", json={"text": canary})
    assert (response.status_code, response.json()["detail"]["code"]) == (502, "extract_failed")
    assert "error_type=ValidationError" in caplog.text
    assert canary not in response.text and canary not in caplog.text


def test_extract_success_logs_counts_without_pasted_values(settings, caplog):
    class Canned:
        def generate(self, text):
            return ModelReply(
                '{"items":[{"field":"name","value":"NameCanary","quote":"NameCanary founded in 2005"}]}',
                "fake",
                input_tokens=1,
                output_tokens=2,
                thought_tokens=3,
            )

    caplog.set_level(logging.INFO, logger="trustmerge.api.extract")
    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=Canned()))
    text = "TextCanary. NameCanary founded in 2005."
    assert client.post("/api/extract", json={"text": text}).status_code == 200
    assert "in_tokens=1 out_tokens=2 thought_tokens=3" in caplog.text
    assert "TextCanary" not in caplog.text and "NameCanary" not in caplog.text


def test_default_extract_settings_and_invalid_thinking_level(monkeypatch):
    keys = ("ENABLED", "AUTH", "PROJECT", "MODEL", "LOCATION", "THINKING", "PER_MINUTE", "TIMEOUT_S")
    for key in keys:
        monkeypatch.delenv(f"TM_EXTRACT_{key}", raising=False)
    settings = load_settings()
    assert not settings.extract_enabled
    assert settings.extract_auth == "file"
    assert settings.extract_model == "gemini-3.8-flash"
    assert settings.extract_location == "global"
    assert settings.extract_thinking == "LOW"
    monkeypatch.setenv("TM_EXTRACT_THINKING", "MINIMAL")
    with pytest.raises(ValueError, match="TM_EXTRACT_THINKING"):
        load_settings()
    monkeypatch.setenv("TM_EXTRACT_THINKING", "LOW")
    monkeypatch.setenv("TM_EXTRACT_AUTH", "metadata")
    with pytest.raises(ValueError, match="TM_EXTRACT_AUTH"):
        load_settings()


def test_limiter_rejects_third_concurrent_http_request(settings):
    entered = threading.Barrier(3)
    release = threading.Event()

    class Blocking:
        def generate(self, text):
            if text in {"one", "two"}:
                entered.wait(timeout=5)
                assert release.wait(timeout=5)
            return ModelReply('{"items":[]}', "fake")

    enabled = replace(settings, extract_enabled=True)
    app = create_app(enabled, extractor=Blocking())
    extract_router = build_extract_router(enabled)
    endpoint = next(route.endpoint for route in extract_router.routes if route.path == "/api/extract")
    assert not inspect.iscoroutinefunction(endpoint)
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server_thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server_thread.start()
        try:
            started_by = time.monotonic() + 5
            while not server.started and time.monotonic() < started_by:
                time.sleep(0.01)
            assert server.started
            with httpx.Client(base_url=origin, trust_env=False) as client, ThreadPoolExecutor(2) as workers:
                first = workers.submit(client.post, "/api/extract", json={"text": "one"})
                second = workers.submit(client.post, "/api/extract", json={"text": "two"})
                try:
                    entered.wait(timeout=5)
                    started = time.monotonic()
                    third = client.post("/api/extract", json={"text": "three"}, timeout=1)
                    assert time.monotonic() - started < 1
                    assert third.status_code == 429
                    assert third.json()["detail"]["code"] == "extract_rate_limited"
                    assert third.headers["Retry-After"] == "5"
                finally:
                    release.set()
                assert first.result(timeout=5).status_code == 200
                assert second.result(timeout=5).status_code == 200
                assert client.post("/api/extract", json={"text": "four"}).status_code == 200
        finally:
            server.should_exit = True
            server_thread.join(timeout=5)
            assert not server_thread.is_alive()


def test_extract_releases_slot_after_model_error(settings):
    class FailUntilGood:
        def generate(self, text):
            if text == "fail":
                raise RuntimeError("canary")
            return ModelReply('{"items":[]}', "fake")

    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=FailUntilGood()))
    texts = ("fail", "fail", "good")
    statuses = [client.post("/api/extract", json={"text": text}).status_code for text in texts]
    assert statuses == [502, 502, 200]
