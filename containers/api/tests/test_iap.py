"""Offline checks for the Google assertion passed to the dedicated jobs service."""

from dataclasses import replace
from time import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Request
from fastapi.testclient import TestClient

from trustmerge_api.config import load_settings
from trustmerge_api.iap import IAP_ISSUER
from trustmerge_api.main import create_app

AUDIENCE = "/projects/123/locations/us-central1/services/example"
EMAIL = "demo@example.org"
HEADER = "X-Goog-IAP-JWT-Assertion"


@pytest.fixture
def signing_key(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    public = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    public.update(kid="test-key", use="sig", alg="ES256")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [public]})
    return key


def assertion(key, **changes):
    now = int(time())
    claims = dict(aud=AUDIENCE, iss=IAP_ISSUER, iat=now, exp=now + 300, sub="google:123", email=EMAIL)
    return jwt.encode(claims | changes, key, algorithm="ES256", headers={"kid": "test-key"})


@pytest.fixture
def private(settings):
    app = create_app(replace(settings, iap_audience=AUDIENCE, iap_allowed_emails=frozenset([EMAIL])))

    @app.get("/caller")
    def caller(request: Request):
        return request.state.iap_subject

    return TestClient(app)


def test_verified_subject(private, signing_key):
    assert private.get("/caller", headers={HEADER: assertion(signing_key, email=EMAIL.upper())}).json() == (
        "google:123"
    )
    assert private.get("/api/health").status_code == 200


@pytest.mark.parametrize("path", ["/api/jobs", "/api/runs", "/docs", "/openapi.json"])
def test_protects_whole_service(private, path):
    assert private.get(path, headers={"X-Goog-Authenticated-User-Email": EMAIL}).status_code == 401


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"aud": "other"}, 401),
        ({"iss": "other"}, 401),
        ({"exp": 1}, 401),
        ({"sub": ""}, 401),
        ({"email": None}, 401),
        ({"email": "other@example.org"}, 403),
    ],
)
def test_refuses_invalid_claims(private, signing_key, changes, status):
    assert private.get("/caller", headers={HEADER: assertion(signing_key, **changes)}).status_code == status


def test_signature_and_duplicates(private, signing_key):
    token = assertion(signing_key)
    other = assertion(ec.generate_private_key(ec.SECP256R1()))
    assert private.get("/caller", headers={HEADER: other}).status_code == 401
    assert private.get("/caller", headers=[(HEADER, token), (HEADER, token)]).status_code == 401


def test_key_service_unreachable_without_cached_keys(private, signing_key, monkeypatch):
    token = assertion(signing_key)

    def offline(self):
        raise jwt.PyJWKClientConnectionError("Offline")

    with monkeypatch.context() as patch:
        patch.setattr(jwt.PyJWKClient, "fetch_data", offline)
        reply = private.get("/caller", headers={HEADER: token})
        assert reply.status_code == 503
        assert reply.headers["retry-after"] == "5"
    metrics = private.get("/api/metrics", headers={HEADER: token}).json()
    (outage,) = [r for r in metrics["routes"] if r["route"] == "iap_unavailable"]
    assert (outage["method"], outage["requests"], outage["server_errors"]) == ("GET", 1, 1)


def test_iap_settings(monkeypatch):
    # The machine-only MCP API already uses Cloud Run IAM and can run jobs without browser IAP.
    monkeypatch.setenv("K_SERVICE", "machine-only")
    monkeypatch.setenv("TM_JOBS_ENABLED", "true")
    assert not load_settings().iap_audience
    monkeypatch.setenv("TM_IAP_ALLOWED_EMAILS", EMAIL)
    with pytest.raises(ValueError, match="requires both"):
        load_settings()
    monkeypatch.delenv("TM_IAP_ALLOWED_EMAILS")
    monkeypatch.setenv("TM_IAP_REQUIRED", "true")
    with pytest.raises(ValueError, match="requires both"):
        load_settings()
    monkeypatch.setenv("TM_IAP_AUDIENCE", AUDIENCE)
    with pytest.raises(ValueError, match="requires both"):
        load_settings()
    for value in ("*@example.org", "example.org", f"{EMAIL},"):
        monkeypatch.setenv("TM_IAP_ALLOWED_EMAILS", value)
        with pytest.raises(ValueError, match="explicit email"):
            load_settings()
    monkeypatch.setenv("TM_IAP_ALLOWED_EMAILS", EMAIL.upper())
    assert load_settings().iap_allowed_emails == {EMAIL}


def test_preflight_and_combined_auth(settings, signing_key):
    app = create_app(
        replace(
            settings,
            api_key="test-api-key",
            iap_audience=AUDIENCE,
            iap_allowed_emails=frozenset([EMAIL]),
            cors_origins=("https://example.org",),
        )
    )
    client = TestClient(app)
    preflight = client.options(
        "/api/runs", headers={"origin": "https://example.org", "access-control-request-method": "POST"}
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "https://example.org"
    headers = {HEADER: assertion(signing_key)}
    assert client.get("/api/runs", headers=headers).status_code == 401
    assert client.get("/api/runs", headers=headers | {"X-API-Key": "test-api-key"}).status_code == 200
