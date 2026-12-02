import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.cloud import firestore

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
    monkeypatch.setattr(CloudJobStore, "usage", lambda self: {})
    caps = client.get("/api/capabilities", headers=headers).json()
    assert caps["matching"]["splink"]["available"] and caps["fusion"]["tuned"]["available"]
    assert not caps["matching"]["jev"]["available"] and not caps["fusion"]["calibrated"]["available"]


def test_only_the_owner_reads_an_unexpired_job(protected, monkeypatch):
    # The demo window is open and the job is unexpired, so the ownership check is the only thing that can
    # hide it. If the `ownerSubject` comparison were deleted, the owner limb would no longer fail.
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    handles = Mock(spec=CloudHandles)
    db = handles.firestore.return_value
    jobs = {
        "a" * 16: {
            "jobId": "a" * 16,
            "ownerSubject": "owner",
            "state": "queued",
            "stage": "queued",
            "createdAt": datetime.now(UTC),
            "expiresAt": datetime.now(UTC) + timedelta(days=1),
            "inputsReady": True,
            "nextDispatchAt": datetime.now(UTC) + timedelta(hours=1),
        }
    }
    ref = db.collection.return_value.document.return_value

    def read(transaction=None):
        snap = Mock()
        snap.exists = True
        snap.to_dict.return_value = dict(jobs["a" * 16])
        return snap

    ref.get.side_effect = read
    store = CloudJobStore(protected, handles)
    assert store.status("a" * 16, "owner") is not None
    assert store.status("a" * 16, "someone-else") is None


def test_expired_jobs_are_hidden_even_from_the_owner(protected):
    handles = Mock(spec=CloudHandles)
    ref = handles.firestore.return_value.collection.return_value.document.return_value
    snap = ref.get.return_value
    snap.to_dict.return_value = {
        "ownerSubject": "owner",
        "expiresAt": datetime.now(UTC) - timedelta(seconds=1),
    }
    store = CloudJobStore(protected, handles)
    assert store.status("a" * 16, "owner") is None


def test_submission_keys_are_scoped_to_google_subjects():
    assert submission_digest("a", "same-key") != submission_digest("b", "same-key")
    import hashlib

    assert submission_digest("雪", "key") == hashlib.sha256('["雪","key"]'.encode()).hexdigest()


def test_cloud_configuration_requires_expiry_and_iap(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_JOB_REGION": "us-central1",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="IAP"):
        load_settings()
    monkeypatch.setenv("TM_IAP_AUDIENCE", "aud")
    monkeypatch.setenv("TM_IAP_ALLOWED_EMAILS", "tester@example.com")
    with pytest.raises(ValueError, match="TM_DEMO_ENDS_AT is required"):
        load_settings()


def test_cloud_configuration_rejects_an_untimed_and_a_misregion_demo(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
        "TM_IAP_AUDIENCE": "aud",
        "TM_IAP_ALLOWED_EMAILS": "tester@example.com",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("TM_DEMO_ENDS_AT", "2030-01-01T00:00:00")  # no timezone
    with pytest.raises(ValueError, match="timezone"):
        load_settings()
    monkeypatch.setenv("TM_DEMO_ENDS_AT", "2030-01-01T00:00:00Z")
    monkeypatch.setenv("TM_CLOUD_JOB_REGION", "us-east1")
    with pytest.raises(ValueError, match="TM_CLOUD_JOB_REGION"):
        load_settings()


def test_cloud_configuration_accepts_a_full_job_resource(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "trustmerge-ms4-demo-587577989771",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_JOB_REGION": "us-central1",
        "TM_CLOUD_DATABASE": "trustmerge-ms4-demo",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
        "TM_IAP_AUDIENCE": "aud",
        "TM_IAP_ALLOWED_EMAILS": "tester@example.com",
        "TM_DEMO_ENDS_AT": "2030-01-01T00:00:00Z",
        "TM_CLOUD_MAX_EXECUTIONS": "30",
    }.items():
        monkeypatch.setenv(name, value)
    s = load_settings()
    assert s.cloud_job_name == "projects/demo/locations/us-central1/jobs/run"
    assert s.cloud_job_region == "us-central1"
    assert s.cloud_max_executions == 30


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
    rows["active"]["dispatches"] = protected.cloud_max_executions
    rows[first.job_id]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(CloudError, match="quota_exceeded"):
        store.create_job(**params)
    assert handles.jobs.return_value.run_job.call_count == 2


def _fake_firestore(monkeypatch, protected):
    """A Firestore stand-in: per-name documents in an in-memory dict, with transaction writes applied to them.

    The real `@transactional` decorator needs a running grid, so it is bypassed (the checks exercise the
    transaction function's body directly, as the emulator check would).
    """
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    handles = Mock(spec=CloudHandles)
    db = handles.firestore.return_value
    rows: dict[str, dict] = {}
    refs: dict[str, Mock] = {}

    def document(name):
        if name not in refs:
            ref = Mock(spec=firestore.DocumentReference)
            ref.id = name

            def read(transaction=None):
                snap = Mock()
                snap.exists = name in rows
                snap.to_dict.return_value = rows.get(name)
                return snap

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
    return CloudJobStore(protected, handles), rows, handles


@pytest.mark.parametrize("dispatches", [0, 30])
def test_a_get_never_dispatches_paid_work(protected, monkeypatch, dispatches):
    store, rows, handles = _fake_firestore(monkeypatch, protected)
    rows["a" * 16] = {
        "jobId": "a" * 16,
        "ownerSubject": "owner",
        "state": "queued",
        "stage": "queued",
        "sourceName": "example",
        "inputKind": "batch",
        "nRows": 1,
        "createdAt": datetime.now(UTC),
        "expiresAt": datetime.now(UTC) + timedelta(days=1),
        "inputsReady": True,
        "nextDispatchAt": datetime.now(UTC) - timedelta(seconds=1),
    }
    rows["active"] = {"dispatches": dispatches}
    # Even with the dispatch quota exhausted, a status read succeeds and starts nothing.
    status = store.status("a" * 16, "owner")
    assert status is not None and status.state == "queued"
    assert handles.jobs.return_value.run_job.call_count == 0


def test_an_expired_lease_is_reconciled_to_worker_lost(protected, monkeypatch):
    store, rows, handles = _fake_firestore(monkeypatch, protected)
    now = datetime.now(UTC)
    rows["a" * 16] = {
        "jobId": "a" * 16,
        "ownerSubject": "owner",
        "state": "running",
        "stage": "matching",
        "sourceName": "example",
        "inputKind": "batch",
        "nRows": 1,
        "createdAt": now - timedelta(hours=2),
        "expiresAt": now + timedelta(days=1),
        "inputsReady": True,
        "nextDispatchAt": now - timedelta(seconds=1),
        "leaseUntil": now - timedelta(hours=1),
    }
    status = store.status("a" * 16, "owner")
    assert status is not None and status.state == "failed"
    assert status.error is not None and status.error.code == "worker_lost"
    assert handles.jobs.return_value.run_job.call_count == 0


@pytest.mark.parametrize("state", ["queued", "succeeded"])
def test_a_replay_after_the_demo_closes_returns_the_job(protected, monkeypatch, state):
    store, rows, handles = _fake_firestore(monkeypatch, protected)
    now = datetime.now(UTC)
    digest = submission_digest("owner", "stable-000")
    rows[digest] = {
        "jobId": "a" * 16,
        "requestDigest": hashlib.sha256(
            json.dumps({"source_name": "example", "n_rows": 1}, sort_keys=True).encode() + b"\0" + b"id\n"
        ).hexdigest(),
        "expiresAt": now + timedelta(days=1),
    }
    rows["a" * 16] = {
        "jobId": "a" * 16,
        "ownerSubject": "owner",
        "state": state,
        "stage": "done",
        "sourceName": "example",
        "inputKind": "batch",
        "nRows": 1,
        "createdAt": now,
        "expiresAt": now + timedelta(days=1),
        "inputsReady": True,
        "rootCreatedAt": now,
    }
    closed = replace(protected, demo_ends_at=(now - timedelta(hours=1)).isoformat())
    store = CloudJobStore(closed, handles)
    store._mark_ready_and_dispatch = Mock()  # argument assertion is the point
    status, created = store.create_job(
        subject="owner",
        key="stable-000",
        job_id="a" * 16,
        spec={"source_name": "example", "n_rows": 1},
        csv_bytes=b"id\n",
    )
    assert not created and status.job_id == "a" * 16
    store._mark_ready_and_dispatch.assert_not_called()
    assert handles.jobs.return_value.run_job.call_count == 0


@pytest.mark.parametrize("counter", ["reserved", "dispatches"])
def test_reserve_rejects_when_either_quota_counter_is_full(protected, monkeypatch, counter):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, protected)
    rows["active"] = {counter: protected.cloud_max_executions}
    with pytest.raises(CloudError, match="quota_exceeded"):
        store.create_job(
            subject="owner",
            key="stable-002",
            job_id="b" * 16,
            spec={"source_name": "example", "n_rows": 1},
            csv_bytes=b"id,name\n1,Example\n",
        )
    assert rows == {"active": {counter: protected.cloud_max_executions}}
    handles.bucket.assert_not_called()
    handles.jobs.assert_not_called()


def test_cloud_status_reports_no_retry(protected, monkeypatch):
    store, rows, _handles = _fake_firestore(monkeypatch, protected)
    rows["a" * 16] = {
        "jobId": "a" * 16,
        "ownerSubject": "owner",
        "state": "failed",
        "stage": "fusing",
        "sourceName": "example",
        "inputKind": "batch",
        "nRows": 1,
        "createdAt": datetime.now(UTC),
        "expiresAt": datetime.now(UTC) + timedelta(days=1),
        "errorCode": "fusion_failed",
        "errorMessage": "boom",
    }
    status = store.status("a" * 16, "owner")
    assert status is not None and status.retry_available is False


def test_page_filters_by_state_and_sorts_newest_first(protected, monkeypatch):
    store, rows, _handles = _fake_firestore(monkeypatch, protected)
    now = datetime.now(UTC)
    for i, (state, age) in enumerate((("queued", 3), ("failed", 2), ("queued", 1))):
        jid = f"{i:016x}"
        rows[jid] = {
            "jobId": jid,
            "ownerSubject": "owner",
            "state": state,
            "stage": "queued",
            "sourceName": "example",
            "inputKind": "batch",
            "nRows": 1,
            "createdAt": now - timedelta(minutes=age),
            "expiresAt": now + timedelta(days=1),
        }
    stream = []
    for jid, data in rows.items():
        doc = Mock()
        doc.id = jid
        doc.to_dict.return_value = data
        stream.append(doc)
    # page() calls collection("jobs").where(...).stream(); route through a chain that returns the docs.
    fake_collection = Mock()
    fake_collection.where.return_value = fake_collection
    fake_collection.stream.side_effect = lambda: iter(list(stream))
    monkeypatch.setattr(store.handles.firestore.return_value, "collection", lambda name: fake_collection)

    page = store.page(20, 0, None, "owner")
    where = fake_collection.where.call_args.kwargs["filter"]
    assert (where.field_path, where.op_string, where.value) == ("ownerSubject", "==", "owner")
    assert page.total == 3
    assert [job.job_id for job in page.items] == ["0000000000000002", "0000000000000001", "0000000000000000"]
    queued = store.page(20, 0, "queued", "owner")
    assert queued.total == 2
    assert {job.job_id for job in queued.items} == {"0000000000000000", "0000000000000002"}


@pytest.mark.parametrize("refusal", ["PermissionDenied", "ResourceExhausted"])
def test_uncertain_and_refused_launch_keep_the_same_submission(protected, monkeypatch, refusal):
    from google.api_core import exceptions
    from google.api_core.exceptions import ServiceUnavailable

    refused = getattr(exceptions, refusal)

    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, protected)
    dispatch = handles.jobs.return_value.run_job
    dispatch.side_effect = [refused("denied"), ServiceUnavailable("reply lost"), None]
    params = dict(
        subject="owner",
        key="one-key-123",
        job_id="c" * 16,
        spec={"source_name": "sample", "n_rows": 1},
        csv_bytes=b"id,name\n1,Example\n",
    )
    with pytest.raises(refused):
        store.create_job(**params)
    with pytest.raises(ServiceUnavailable):
        store.create_job(**params)
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**params)
    assert dispatch.call_count == 2
    rows[params["job_id"]]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    status, created = store.create_job(**params)
    assert not created and status.state == "queued"
    assert dispatch.call_count == 3
    assert rows["active"]["dispatches"] == 2  # the explicit server refusal never started an execution
    rows[params["job_id"]]["createdAt"] -= timedelta(hours=2)
    assert store.status(params["job_id"], "owner").error.code == "worker_lost"
    assert dispatch.call_count == 3


def test_cloud_error_mapping_only_retries_service_errors():
    from google.api_core.exceptions import Aborted, RetryError

    from trustmerge_api.jobs.cloud_routes import _answer_cloud

    def contention():
        raise ValueError("commit attempts exhausted") from Aborted("contention")

    def bad_record():
        raise ValueError("unexpected record")

    def retry_exhausted():
        raise RetryError("failed", Aborted("busy"))

    for failure in (contention, retry_exhausted):
        response = _answer_cloud(failure)
        assert response.status_code == 503 and b"queue_unavailable" in response.body
    with pytest.raises(ValueError, match="unexpected record"):
        _answer_cloud(bad_record)


def test_acknowledgment_outage_preserves_the_accepted_launch(protected, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    store, rows, handles = _fake_firestore(monkeypatch, protected)
    tx = handles.firestore.return_value.transaction.return_value
    write = tx.update.side_effect

    def fail_acknowledgment(ref, fields, **kwargs):
        if fields == {"dispatchConfirmed": True}:
            raise ServiceUnavailable("offline")
        return write(ref, fields, **kwargs)

    tx.update.side_effect = fail_acknowledgment
    status, created = store.create_job(
        subject="owner",
        key="ack-loss",
        job_id="a" * 16,
        spec={"source_name": "sample", "n_rows": 1},
        csv_bytes=b"id,name\n1,Example\n",
    )
    assert created and status.state == "queued"
    assert rows["active"]["dispatches"] == handles.jobs.return_value.run_job.call_count == 1
