"""Keep the result authorization and integrity checks in the offline API suite."""

import hashlib
import json
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from trustmerge_api.jobs import results
from trustmerge_api.jobs.browser import COOKIE_NAME
from trustmerge_api.jobs.cloud import CloudHandles
from trustmerge_api.jobs.results import CloudResults, CloudResultUnavailable, PublishedResult
from trustmerge_api.main import create_app
from trustmerge_api.runs import InvalidRun

ORIGIN = "https://jobs.example.org"
JOB = "a" * 16
RUN_PATH = f"/api/runs/job-{JOB}"
ATTEMPT = "b" * 32
PREFIX = f"jobs/{JOB}/attempts/{ATTEMPT}"


@pytest.fixture
def result_client(settings, monkeypatch):
    settings = replace(
        settings, jobs_enabled=True, cloud_project="demo-trustmerge", cloud_trusted_origins=(ORIGIN,)
    )
    owner_cookie = token_urlsafe(32)
    row = {
        "ownerSubject": hashlib.sha256(owner_cookie.encode()).hexdigest(),
        "state": "succeeded",
        "expiresAt": datetime.now(UTC) + timedelta(days=1),
        "attemptId": ATTEMPT,
        "runId": "worker-run",
        "manifestPath": f"{PREFIX}/manifest.json",
        "manifestGeneration": "10",
    }
    db = Mock()
    doc = db.collection.return_value.document.return_value
    doc.get.return_value.to_dict.return_value = row
    storage = Mock()
    monkeypatch.setattr(CloudHandles, "firestore", lambda _: db)
    monkeypatch.setattr(CloudHandles, "bucket", lambda _: storage)
    client = TestClient(create_app(settings), base_url=ORIGIN)
    client.cookies.set(COOKIE_NAME, owner_cookie)
    return client, row, storage


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ownerSubject", "another-owner"),
        ("expiresAt", datetime(2020, 1, 1, tzinfo=UTC)),
        ("state", "running"),
    ],
)
def test_ineligible_job_cannot_read_or_write_its_result(result_client, field, value):
    client, row, storage = result_client
    row[field] = value
    for suffix in ("", "/cells", "/records", "/export.csv", "/decisions", "/decisions.jsonl"):
        response = client.get(RUN_PATH + suffix)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
    reply = client.post(
        RUN_PATH + "/decisions",
        headers={"origin": ORIGIN},
        json={"cell_id": "sample.name", "action": "edit", "value": "Example"},
    )
    assert reply.status_code == 404
    storage.blob.assert_not_called()


def test_cloud_browser_cannot_open_the_shared_local_run(result_client, settings):
    client, _, storage = result_client
    local_run = next(p.name for p in settings.runs_dir.iterdir() if (p / "fused.csv").is_file())
    assert client.get("/api/runs").json() == []
    assert client.get(f"/api/runs/{local_run}").status_code == 404
    storage.blob.assert_not_called()


def test_result_file_checksum_is_verified_before_parsing(result_client):
    client, _, bucket = result_client
    manifest = Mock()
    manifest.size = 100
    digest = hashlib.sha256(b"_id,name\noriginal,Original\n").hexdigest()
    manifest.download_as_bytes.return_value = json.dumps(
        {
            "version": 1,
            "runId": "worker-run",
            "files": {
                name: {"generation": "20", "sha256": digest}
                for name in ("fused.csv", "candidates.csv", "run.json")
            },
        }
    ).encode()
    changed = Mock()
    changed.size = 23
    changed.download_to_filename.side_effect = lambda name, **_: Path(name).write_bytes(
        b"_id,name\nother,Altered\n"
    )
    bucket.blob.side_effect = [manifest, changed]
    reply = client.get(RUN_PATH + "/export.csv")
    assert reply.status_code == 422 and "checksum" in reply.json()["detail"]
    assert bucket.blob.call_args.args == (f"{PREFIX}/fused.csv",)
    assert bucket.blob.call_args.kwargs == {"generation": 20}
    assert changed.download_to_filename.call_args.kwargs["if_generation_match"] == 20


def test_two_results_can_stay_in_cache_and_the_third_evicts_the_oldest(monkeypatch):
    reader = CloudResults(Mock(), ())
    first = PublishedResult(JOB, "job-first", "worker-run", PREFIX, 11, datetime.now(UTC))
    second = replace(first, run_id="job-second")
    third = replace(first, run_id="job-third")
    loader = Mock(side_effect=lambda _: Mock())
    monkeypatch.setattr(reader, "_load", loader)

    expected_first = reader._get_parsed(first)
    expected_second = reader._get_parsed(second)
    assert reader._get_parsed(first) is expected_first  # first is now the newest
    reader._get_parsed(third)
    assert reader._get_parsed(first) is expected_first
    assert reader._get_parsed(second) is not expected_second  # second was evicted
    assert loader.call_count == 4


def test_waiting_result_reader_sees_load_failure_then_can_retry(monkeypatch):
    reader = CloudResults(Mock(), ())
    result = PublishedResult(JOB, "job-first", "worker-run", PREFIX, 11, datetime.now(UTC))
    started, waiting, release = Event(), Event(), Event()

    class ObservedFuture(Future):
        def result(self, timeout=None):
            waiting.set()
            return super().result(timeout)

    def fail(_result):
        started.set()
        assert release.wait(5)
        raise InvalidRun("Storage read failed")

    monkeypatch.setattr(results, "Future", ObservedFuture)
    monkeypatch.setattr(reader, "_load", fail)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(reader._get_parsed, result)
        try:
            assert started.wait(5)
            second = pool.submit(reader._get_parsed, result)
            assert waiting.wait(5)
        finally:
            release.set()
        for requested in (first, second):
            with pytest.raises(InvalidRun, match="Storage read failed"):
                requested.result(timeout=5)

    recovered = Mock()
    monkeypatch.setattr(reader, "_load", lambda _: recovered)
    assert reader._get_parsed(result) is recovered


def test_result_download_timeout_is_retryable(result_client):
    client, _, bucket = result_client
    bucket.blob.side_effect = TimeoutError("storage request timed out")
    assert client.get(RUN_PATH).status_code == 503


def test_waiting_reader_has_a_time_limit():
    reader = CloudResults(Mock(), ())
    result = PublishedResult(JOB, "job-first", "worker-run", PREFIX, 11, datetime.now(UTC))
    pending = Mock()
    pending.result.side_effect = TimeoutError("waiting for another reader")
    reader._loading[result] = pending
    with pytest.raises(CloudResultUnavailable):
        reader._get_parsed(result)
    pending.result.assert_called_once_with(timeout=60)
