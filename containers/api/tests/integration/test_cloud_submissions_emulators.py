"""Exercise Firestore transactions and recovery after a lost Storage response."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore, storage

from trustmerge_api.jobs.cloud import CloudHandles, CloudJobStore, submission_digest


def test_lost_upload_can_be_replayed_by_its_owner(settings, monkeypatch):
    fs = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
    gcs = os.environ.get("STORAGE_EMULATOR_HOST", "")
    if not fs or not gcs:
        pytest.skip("requires local Firestore and Cloud Storage emulators")
    assert urlsplit("//" + fs).hostname in {"localhost", "127.0.0.1"}
    assert urlsplit(gcs).hostname in {"localhost", "127.0.0.1"} and urlsplit(gcs).scheme == "http"

    project = "demo-trustmerge"
    job_id = submission_digest("owner", uuid4().hex)[:16]
    db = firestore.Client(project=project, database="api-" + job_id, credentials=AnonymousCredentials())
    gcs_client = storage.Client(project=project, credentials=AnonymousCredentials())
    bucket = gcs_client.create_bucket("api-" + job_id)
    handles = Mock(spec=CloudHandles)
    handles.firestore.return_value = db
    handles.bucket.return_value = bucket
    opts = replace(
        settings,
        cloud_project=project,
        cloud_job_name=f"projects/{project}/locations/us-central1/jobs/test",
        demo_ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )
    store = CloudJobStore(opts, handles)
    params = dict(
        subject="owner",
        key="emulator-upload",
        job_id=job_id,
        spec={"source_name": "test", "n_rows": 1},
        csv_bytes=b"id,name\n1,Example\n",
    )
    upload = storage.Blob.upload_from_string

    def lose_first_reply(blob, *args, **kwargs):
        upload(blob, *args, **kwargs)
        raise ServiceUnavailable("lost upload response")

    with monkeypatch.context() as m:
        m.setattr(storage.Blob, "upload_from_string", lose_first_reply)
        with pytest.raises(ServiceUnavailable):
            store.create_job(**params)
    original = bucket.get_blob(f"jobs/{job_id}/input/spec.json")
    status, created = store.create_job(**params)
    assert not created and status.job_id == job_id
    assert bucket.get_blob(original.name).generation == original.generation
    assert bucket.blob(f"jobs/{job_id}/input/upload.csv").download_as_bytes() == params["csv_bytes"]
    assert store.status(job_id, "another-user") is None
    assert store.page(10, 0, None, "another-user").total == 0
    assert store.page(10, 0, None, "owner").total == 1
    assert handles.jobs.return_value.run_job.call_count == 1
