from dataclasses import replace

from fastapi.testclient import TestClient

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
