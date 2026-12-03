"""The W&B key on Vertex AI: read from Secret Manager when the training job runs, never logged."""

import base64
import io
import json
import os
import urllib.error

import pytest

from fusion_engine import tracking

SECRET = "projects/trustmerge/secrets/wandb-api-key/versions/latest"


def test_key_comes_from_secret_manager_and_is_never_logged(monkeypatch, caplog, capsys):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request)
        if len(requests) == 1:
            body = {"access_token": "tok"}
        else:
            body = {"payload": {"data": base64.b64encode(b"s3cr3t-key").decode()}}
        return io.BytesIO(json.dumps(body).encode())

    tracking.ensure_api_key(urlopen=fake_urlopen)
    assert os.environ["WANDB_API_KEY"] == "s3cr3t-key"
    assert requests[0].get_header("Metadata-flavor") == "Google"
    assert requests[1].full_url == f"https://secretmanager.googleapis.com/v1/{SECRET}:access"
    assert requests[1].get_header("Authorization") == "Bearer tok"
    out = capsys.readouterr()
    assert "s3cr3t-key" not in caplog.text + out.out + out.err


def test_an_existing_key_is_left_alone(monkeypatch):
    monkeypatch.setenv("WANDB_API_KEY", "from-env")
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    tracking.ensure_api_key(urlopen=lambda *a, **k: pytest.fail("Secret Manager was called"))
    assert os.environ["WANDB_API_KEY"] == "from-env"


def test_no_secret_name_means_nothing_to_fetch(monkeypatch):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.delenv("WANDB_API_KEY_SECRET", raising=False)
    tracking.ensure_api_key(urlopen=lambda *a, **k: pytest.fail("Secret Manager was called"))
    assert "WANDB_API_KEY" not in os.environ


def test_a_refused_secret_names_the_secret_not_the_key(monkeypatch):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    calls = []

    def refusing_urlopen(request, timeout=None):
        calls.append(request)
        if len(calls) == 1:
            return io.BytesIO(json.dumps({"access_token": "tok"}).encode())
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    with pytest.raises(RuntimeError, match=r"wandb-api-key.*HTTP 403"):
        tracking.ensure_api_key(urlopen=refusing_urlopen)
    assert "WANDB_API_KEY" not in os.environ
