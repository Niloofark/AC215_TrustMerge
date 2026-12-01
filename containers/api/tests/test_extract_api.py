import asyncio
import json
import logging
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from trustmerge_api.extract.routes import ExtractBodyMiddleware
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


def test_api_key_runs_before_extract_body_checks(settings):
    client = TestClient(create_app(replace(settings, api_key="key"), extractor=FakeExtractor()))
    response = client.post("/api/extract", content="x" * 262_145, headers={"Content-Type": "text/plain"})
    assert response.status_code == 401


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
    for content in ("{", "[]", "null", '{"type":"user"}'):
        path = tmp_path / "key.json"
        path.write_text(content)
        monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(path))
        assert client.get("/api/capabilities").json()["extract"]["available"] is False
    path.write_text('{"type":"service_account"}')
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


def test_limiter_rejects_third_thread(settings):
    entered = threading.Barrier(3)
    release = threading.Event()

    class Blocking:
        def generate(self, text):
            entered.wait(timeout=2)
            release.wait(timeout=2)
            return ModelReply('{"items":[]}', "fake")

    client = TestClient(create_app(replace(settings, extract_enabled=True), extractor=Blocking()))
    replies = []

    def call(text):
        replies.append(client.post("/api/extract", json={"text": text}))

    first = threading.Thread(target=call, args=("one",))
    second = threading.Thread(target=call, args=("two",))
    first.start()
    second.start()
    entered.wait(timeout=2)
    third = client.post("/api/extract", json={"text": "three"})
    assert (third.status_code, third.json()["detail"]["code"], third.headers["Retry-After"]) == (
        429,
        "extract_rate_limited",
        "5",
    )
    release.set()
    first.join()
    second.join()
    assert [reply.status_code for reply in replies] == [200, 200]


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
