from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from trustmerge_api.config import load_settings
from trustmerge_api.iap import IapMiddleware
from trustmerge_api.jobs.cloud import CloudHandles, CloudJobStore, submission_digest
from trustmerge_api.main import create_app

ORIGIN = "https://jobs.example.org"


@pytest.fixture
def protected(settings):
    return replace(
        settings,
        jobs_enabled=True,
        iap_audience="/projects/123/services/test",
        iap_allowed_emails=frozenset({"person@example.org"}),
        cloud_project="demo-test",
        cloud_database="test",
        cloud_bucket="test",
        cloud_job_name="projects/demo-test/locations/us-central1/jobs/test",
        cloud_trusted_origins=(ORIGIN,),
        demo_ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )


def test_browser_policy_and_available_methods(protected, monkeypatch):
    client = TestClient(create_app(protected))
    body = {"entry": {"name": "Example"}}
    assert client.post("/api/jobs/single", json=body).status_code == 401
    monkeypatch.setattr(IapMiddleware, "subject", lambda self, token: "verified-user")
    headers = {"x-goog-iap-jwt-assertion": "unit-test", "idempotency-key": "unit-key-01"}
    for origin in ({}, {"origin": "https://other.invalid"}):
        assert client.post("/api/jobs/single", json=body, headers=headers | origin).status_code == 403
    caps = client.get("/api/capabilities", headers=headers).json()
    assert caps["matching"]["splink"]["available"] and caps["fusion"]["tuned"]["available"]
    assert not caps["matching"]["jev"]["available"] and not caps["fusion"]["calibrated"]["available"]


def test_other_users_and_expired_jobs_are_hidden(protected):
    handles = Mock(spec=CloudHandles)
    ref = handles.firestore.return_value.collection.return_value.document.return_value
    snap = ref.get.return_value
    snap.to_dict.return_value = {
        "ownerSubject": "owner",
        "expiresAt": datetime.now(UTC) - timedelta(seconds=1),
    }
    store = CloudJobStore(protected, handles)
    assert store.status("a" * 16, "owner") is None
    assert store.status("a" * 16, "someone-else") is None


def test_submission_keys_are_scoped_to_google_subjects():
    assert submission_digest("a", "same-key") != submission_digest("b", "same-key")
    import hashlib

    assert submission_digest("雪", "key") == hashlib.sha256('["雪","key"]'.encode()).hexdigest()


def test_cloud_configuration_requires_expiry_and_iap(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "job",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="IAP"):
        load_settings()
    monkeypatch.setenv("TM_IAP_AUDIENCE", "aud")
    monkeypatch.setenv("TM_IAP_ALLOWED_EMAILS", "tester@example.com")
    with pytest.raises(ValueError):
        load_settings()


def test_same_submission_recovers_after_input_upload_failure(protected, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable
    from google.cloud import firestore

    from trustmerge_api.jobs.cloud import CloudError

    # Keep the transaction boundaries visible. The emulator check exercises the actual SDK transaction.
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    handles = Mock(spec=CloudHandles)
    db = handles.firestore.return_value
    rows, refs = {}, {}

    def document(name):
        if name not in refs:
            ref = Mock(spec=firestore.DocumentReference)
            ref.id = name

            def read(transaction=None):
                snapshot = Mock()
                snapshot.exists = name in rows
                snapshot.to_dict.return_value = rows.get(name)
                return snapshot

            ref.get.side_effect = read
            refs[name] = ref
        return refs[name]

    db.collection.return_value.document.side_effect = document

    def write(ref, fields, **kwargs):
        row = rows.setdefault(ref.id, {})
        for name, value in fields.items():
            row[name] = row.get(name, 0) + value.value if isinstance(value, firestore.Increment) else value

    tx = db.transaction.return_value
    tx.create.side_effect = tx.set.side_effect = tx.update.side_effect = write
    store = CloudJobStore(protected, handles)
    stage = Mock(side_effect=[ServiceUnavailable("offline"), None])
    monkeypatch.setattr(store, "_stage_inputs", stage)
    params = dict(
        subject="owner",
        key="stable-001",
        job_id="a" * 16,
        spec={"source_name": "example", "n_rows": 1},
        csv_bytes=b"id,name\n1,Example\n",
    )
    with pytest.raises(ServiceUnavailable):
        store.create_job(**params)
    assert not rows["a" * 16]["inputsReady"]
    first, _ = store.create_job(**params)
    replay, created = store.create_job(**params)
    assert not created and replay.job_id == first.job_id
    assert handles.jobs.return_value.run_job.call_count == 1
    with pytest.raises(CloudError, match="idempotency_conflict"):
        store.create_job(**(params | {"csv_bytes": b"different"}))
    # A lost dispatch response can be retried after the reservation expires.
    rows[first.job_id]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    store.create_job(**params)
    assert handles.jobs.return_value.run_job.call_count == 2
    rows["quota:active"]["dispatches"] = protected.cloud_max_executions
    rows[first.job_id]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(CloudError, match="quota_exceeded"):
        store.create_job(**params)
    assert handles.jobs.return_value.run_job.call_count == 2
