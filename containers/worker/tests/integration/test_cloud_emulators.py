"""Opt-in SDK integration. Start both local emulators and set their endpoint variables."""

import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore, storage

from tm_worker import cloud


def test_emulators_publish_one_result(tmp_path, monkeypatch):
    fs = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
    gcs = os.environ.get("STORAGE_EMULATOR_HOST", "")
    if not fs or not gcs:
        pytest.skip("requires local Firestore and Cloud Storage emulators")
    assert urlsplit("//" + fs).hostname in {"127.0.0.1", "localhost"}
    assert urlsplit(gcs).scheme == "http" and urlsplit(gcs).hostname in {"127.0.0.1", "localhost"}
    project = "demo-trustmerge"
    db = firestore.Client(project=project, database="worker-test", credentials=AnonymousCredentials())
    store = storage.Client(project=project, credentials=AnonymousCredentials())
    job_id = uuid.uuid4().hex[:16]
    bucket = store.create_bucket("worker-test-" + job_id)
    now = datetime.now(UTC)
    ref = db.collection("jobs").document(job_id)
    ends = now + timedelta(days=1)
    ref.set(
        {
            "jobId": job_id,
            "state": "queued",
            "sourceName": "example",
            "inputsReady": True,
            "createdAt": now,
            "rootCreatedAt": now,
            "expiresAt": ends,
        }
    )
    prefix = "jobs/" + job_id + "/input/"
    bucket.blob(prefix + "spec.json").upload_from_string(
        json.dumps({"job_id": job_id, "source_name": "example"})
    )
    bucket.blob(prefix + "upload.csv").upload_from_string("id,name\n1,Example\n")

    def compute(settings, job, *, stop_at):
        assert (job / "input/upload.csv").read_text() == "id,name\n1,Example\n"
        result = tmp_path / "run"
        result.mkdir()
        (result / "run.json").write_text(json.dumps({"run_id": "run", "added_source": "example"}))
        for f in ("fused.csv", "candidates.csv"):
            (result / f).write_text("id,name\n1,Example\n")
        return result

    run = Mock(side_effect=compute)
    monkeypatch.setattr(cloud, "run_once", run)
    for _ in range(2):
        cloud.execute(Mock(), db, bucket, job_id, ends)
    assert run.call_count == 1
    record = ref.get().to_dict()
    assert record["state"] == "succeeded"
    manifest = bucket.blob(record["manifestPath"], generation=int(record["manifestGeneration"]))
    data = json.loads(manifest.download_as_bytes())
    assert set(data["files"]) == set(cloud.REQUIRED_FILES)
    for name, meta in data["files"].items():
        import hashlib

        blob = bucket.blob(manifest.name.rsplit("/", 1)[0] + "/" + name, generation=int(meta["generation"]))
        blob.reload()
        assert abs((blob.custom_time - now).total_seconds()) < 0.001
        assert hashlib.sha256(blob.download_as_bytes()).hexdigest() == meta["sha256"]
