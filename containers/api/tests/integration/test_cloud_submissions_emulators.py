"""Exercise Firestore transactions and recovery after a lost Storage response."""

import hashlib
import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore, storage

from trustmerge_api.jobs.browser import COOKIE_NAME
from trustmerge_api.jobs.cloud import CloudError, CloudHandles, CloudJobStore, submission_digest
from trustmerge_api.main import create_app


@pytest.fixture
def emulators():
    fs = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
    gcs = os.environ.get("STORAGE_EMULATOR_HOST", "")
    if not fs or not gcs:
        pytest.skip("requires local Firestore and Cloud Storage emulators")
    assert urlsplit("//" + fs).hostname in {"localhost", "127.0.0.1"}
    assert urlsplit(gcs).hostname in {"localhost", "127.0.0.1"} and urlsplit(gcs).scheme == "http"

    project = "demo-trustmerge"
    name = "api-" + uuid4().hex[:16]
    db = firestore.Client(project=project, database=name, credentials=AnonymousCredentials())
    gcs_client = storage.Client(project=project, credentials=AnonymousCredentials())
    return project, db, gcs_client.create_bucket(name)


def test_lost_upload_can_be_replayed_by_its_owner(settings, monkeypatch, emulators):
    project, db, bucket = emulators
    job_id = submission_digest("owner", uuid4().hex)[:16]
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


def test_kubernetes_outcomes_settle_the_firestore_budget(settings, emulators):
    project, db, bucket = emulators
    dispatcher = Mock()
    handles = Mock(spec=CloudHandles)
    handles.firestore.return_value = db
    handles.bucket.return_value = bucket
    handles.dispatcher.return_value = dispatcher
    opts = replace(
        settings,
        cloud_project=project,
        k8s_job_template="/config/job.json",
        k8s_job_namespace="ms4-jobs",
        demo_ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )
    store = CloudJobStore(opts, handles)
    quota = db.collection("quota").document("active")

    def submit(key):
        job_id = submission_digest("owner", key)[:16]
        params = dict(subject="owner", key=key, job_id=job_id, spec={"n_rows": 1}, csv_bytes=b"id\n1\n")
        return job_id, params

    refused_id, refused = submit("k8s-refused")
    dispatcher.dispatch.return_value = "refused"
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**refused)
    assert quota.get().to_dict()["dispatches"] == 0
    assert db.collection("jobs").document(refused_id).get().to_dict()["dispatchConfirmed"] is False

    uncertain_id, uncertain = submit("k8s-uncertain")
    dispatcher.dispatch.return_value = "uncertain"
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**uncertain)
    assert quota.get().to_dict()["dispatches"] == 1
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**uncertain)

    confirmed_id, confirmed = submit("k8s-confirmed")
    dispatcher.dispatch.return_value = "confirmed"
    status, created = store.create_job(**confirmed)
    assert created and status.state == "queued"
    row = db.collection("jobs").document(confirmed_id).get().to_dict()
    assert (row["dispatchConfirmed"], row["dispatchCount"], row["inputsReady"]) == (True, 1, True)
    assert quota.get().to_dict() == {"reserved": 3, "dispatches": 2}
    assert [c.args for c in dispatcher.dispatch.call_args_list] == [
        (refused_id, 1),
        (uncertain_id, 1),
        (confirmed_id, 1),
    ]
    handles.jobs.assert_not_called()


def test_anonymous_browser_can_submit_review_and_export_only_its_job(settings, monkeypatch, emulators):
    project, db, bucket = emulators
    origin = "https://jobs.example.org"
    settings = replace(
        settings,
        jobs_enabled=True,
        cloud_project=project,
        cloud_database=db._database,
        cloud_bucket=bucket.name,
        cloud_job_name=f"projects/{project}/locations/us-central1/jobs/test",
        cloud_trusted_origins=(origin,),
        demo_ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )
    launcher = Mock()
    monkeypatch.setattr(CloudHandles, "firestore", lambda _: db)
    monkeypatch.setattr(CloudHandles, "bucket", lambda _: bucket)
    monkeypatch.setattr(CloudHandles, "jobs", lambda _: launcher)
    owner = TestClient(create_app(settings), base_url=origin)
    visitor = TestClient(create_app(settings), base_url=origin)

    assert owner.get("/api/capabilities").json()["browser_jobs"]
    visitor.get("/api/capabilities")
    headers = {"Origin": origin, "Idempotency-Key": "public-browser-submission"}
    body = {"entry": {"name": "Example Company", "country": "Canada"}}
    created = owner.post("/api/jobs/single", headers=headers, json=body)
    assert created.status_code == 201, created.text
    job_id = created.json()["job_id"]
    assert owner.post("/api/jobs/single", headers=headers, json=body).json()["job_id"] == job_id
    assert launcher.run_job.call_count == 1
    assert visitor.get("/api/jobs").json()["total"] == 0
    assert visitor.get(f"/api/jobs/{job_id}").status_code == 404
    ref = db.collection("jobs").document(job_id)
    row = ref.get().to_dict()
    cookie = owner.cookies.get(COOKIE_NAME)
    assert row["ownerSubject"] == hashlib.sha256(cookie.encode()).hexdigest()
    assert cookie not in str(row)

    # The worker publishes files and this generation-pinned manifest before exposing the pointer.
    attempt = uuid4().hex
    folder = f"jobs/{job_id}/attempts/{attempt}"
    artifact_id = "synthetic-merged-run"
    artifacts = {
        "fused.csv": b"_id,name,country\ncluster-1,Example Company,Canada\n",
        "candidates.csv": (
            b"cluster_id,attribute,record_id,source,value\ncluster-1,name,ref,sample,Example Company\n"
        ),
        "run.json": json.dumps({"run_id": artifact_id, "method": "splink+tuned"}).encode(),
    }
    files = {}
    for name, content in artifacts.items():
        blob = bucket.blob(f"{folder}/{name}")
        blob.upload_from_string(content, if_generation_match=0)
        files[name] = {"generation": str(blob.generation), "sha256": hashlib.sha256(content).hexdigest()}
    manifest = bucket.blob(f"{folder}/manifest.json")
    manifest.upload_from_string(json.dumps({"version": 1, "runId": artifact_id, "files": files}))
    ref.update(
        {
            "state": "succeeded",
            "stage": "done",
            "runId": artifact_id,
            "attemptId": attempt,
            "manifestPath": manifest.name,
            "manifestGeneration": str(manifest.generation),
        }
    )
    run_id = owner.get(f"/api/jobs/{job_id}").json()["run_id"]
    base = f"/api/runs/{run_id}"
    response = owner.get(base)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert run_id not in {item["run_id"] for item in visitor.get("/api/runs").json()}
    for suffix in ("", "/cells", "/records", "/export.csv", "/decisions", "/decisions.jsonl"):
        assert visitor.get(base + suffix).status_code == 404
    assert visitor.head(base + "/export.csv").status_code == 404
    cell = next(
        cell for cell in owner.get(base + "/cells?status=all").json()["items"] if cell["attribute"] == "name"
    )
    review = {"cell_id": cell["cell_id"], "action": "edit", "value": "Reviewed Company"}
    assert visitor.post(base + "/decisions", headers={"Origin": origin}, json=review).status_code == 404
    assert (
        owner.post(
            base + "/decisions", headers={"Origin": "https://another.invalid"}, json=review
        ).status_code
        == 403
    )
    reply = owner.post(base + "/decisions", headers={"Origin": origin}, json=review)
    assert reply.status_code == 201, reply.text

    # A fresh server reads the durable review, with the same browser cookie.
    reloaded = TestClient(create_app(settings), base_url=origin)
    reloaded.cookies.set(COOKIE_NAME, cookie)
    assert reloaded.get(base + "/decisions").json()[0]["value"] == "Reviewed Company"
    assert "Reviewed Company" in reloaded.get(base + "/export.csv").text
    (stored,) = db.collection("reviews").stream()
    assert stored.to_dict()["expiresAt"] == row["expiresAt"]
    ref.update({"expiresAt": datetime.now(UTC) - timedelta(seconds=1)})
    assert owner.get(base + "/export.csv").status_code == 404
    assert owner.get(f"/api/jobs/{job_id}").status_code == 404
