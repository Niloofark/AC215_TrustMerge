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
