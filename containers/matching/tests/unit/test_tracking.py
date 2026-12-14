"""W&B logging of matching's trained models (tracking.py), with fakes for Secret Manager and W&B."""

import base64
import io
import json
import sys
import types
import urllib.error
from pathlib import Path

import pytest

import tracking

SECRET = "projects/trustmerge/secrets/wandb-api-key/versions/latest"


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(calls):
    def urlopen(request, timeout):
        calls.append((request.full_url, dict(request.header_items())))
        if "metadata.google.internal" in request.full_url:
            return Response(json.dumps({"access_token": "tok"}).encode())
        payload = base64.b64encode(b"the-key").decode()
        return Response(json.dumps({"payload": {"data": payload}}).encode())

    return urlopen


def test_read_secret_uses_the_machine_token_then_secret_manager():
    calls = []
    assert tracking.read_secret(SECRET, urlopen=fake_urlopen(calls)) == "the-key"
    (metadata_url, metadata_headers), (secret_url, secret_headers) = calls
    assert metadata_url == tracking.METADATA_TOKEN_URL
    assert metadata_headers == {"Metadata-flavor": "Google"}
    assert secret_url == f"https://secretmanager.googleapis.com/v1/{SECRET}:access"
    assert secret_headers == {"Authorization": "Bearer tok"}


def test_ensure_api_key_reads_the_secret_only_when_no_key_is_set(monkeypatch):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    calls = []
    tracking.ensure_api_key(urlopen=fake_urlopen(calls))
    assert tracking.os.environ["WANDB_API_KEY"] == "the-key"
    tracking.ensure_api_key(urlopen=fake_urlopen(calls))  # already set: no second read
    assert len(calls) == 2


def test_ensure_api_key_does_nothing_without_a_secret_name(monkeypatch):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.delenv("WANDB_API_KEY_SECRET", raising=False)
    tracking.ensure_api_key(urlopen=lambda *a, **k: pytest.fail("no call expected"))
    assert "WANDB_API_KEY" not in tracking.os.environ


def test_a_refused_secret_names_the_secret_but_not_a_value(monkeypatch):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)

    def refused(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    with pytest.raises(RuntimeError, match=f"could not read the W&B key from {SECRET}: HTTP 403"):
        tracking.ensure_api_key(urlopen=refused)


def test_no_entries_log_nothing():
    assert tracking.log_trained_models([], {"cutoff": 0.001}) is None


def test_each_trained_pair_becomes_an_aliased_artifact(tmp_path: Path, monkeypatch):
    for name in ("model.json", "meta.json"):
        (tmp_path / name).write_text("{}")
    logged = {"artifacts": [], "finished": False}

    class Artifact:
        def __init__(self, name, type, description, metadata):
            self.name, self.type, self.files = name, type, []

        def add_file(self, path):
            self.files.append(Path(path).name)

    class Run:
        url = "https://wandb.example/run"

        def __init__(self):
            self.summary = {}
            logged["run"] = self

        def log_artifact(self, artifact, aliases):
            logged["artifacts"].append((artifact.name, artifact.type, artifact.files, aliases))

        def finish(self):
            logged["finished"] = True

    def init(**kwargs):
        logged["init"] = kwargs
        return Run()

    monkeypatch.setitem(sys.modules, "wandb", types.SimpleNamespace(init=init, Artifact=Artifact))
    monkeypatch.setenv("WANDB_API_KEY", "set")
    monkeypatch.setenv("WANDB_PROJECT", "tm-test")
    monkeypatch.setenv("WANDB_DIR", str(tmp_path))
    entry = {
        "pair": "dbpedia__forbes",
        "key": "ab" * 32,
        "dir": str(tmp_path),
        "meta": {"info": {"prior": 0.01, "training_pairs": [400, 500]}},
    }
    assert tracking.log_trained_models([entry], {"cutoff": 0.001}) == Run.url
    assert logged["init"]["project"] == "tm-test"
    assert logged["init"]["job_type"] == "matching-train"
    assert logged["artifacts"] == [
        (
            "matching-model-dbpedia__forbes",
            "model",
            ["model.json", "meta.json"],
            ["latest", "key-" + "ab" * 8],
        )
    ]
    assert logged["run"].summary["dbpedia__forbes/prior"] == 0.01
    assert logged["finished"]
