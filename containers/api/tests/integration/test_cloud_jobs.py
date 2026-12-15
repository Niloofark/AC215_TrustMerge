"""Offline checks for the public jobs service: browser ownership, origin, and the cloud store."""

import hashlib
import json
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.cloud import firestore
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import ReadTimeoutError

from trustmerge_api.config import load_settings
from trustmerge_api.jobs.browser import COOKIE_NAME, MAX_AGE_SECONDS
from trustmerge_api.jobs.cloud import CloudHandles, CloudJobStore, submission_digest
from trustmerge_api.main import create_app

ORIGIN = "https://jobs.example.org"
RENDERED_JOB = Path(__file__).resolve().parents[1] / "fixtures" / "k8s" / "worker-job.json"


def _token() -> str:
    return secrets.token_urlsafe(32)


@pytest.fixture
def public(settings):
    return replace(
        settings,
        jobs_enabled=True,
        cloud_project="demo-test",
        cloud_database="test",
        cloud_bucket="test",
        cloud_job_name="projects/demo-test/locations/us-central1/jobs/test",
        cloud_trusted_origins=(ORIGIN,),
        demo_ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )


def cookie(token: str) -> dict[str, str]:
    return {"cookie": f"{COOKIE_NAME}={token}"}


def test_browser_policy_and_available_methods(public, monkeypatch):
    client = TestClient(create_app(public))
    body = {"entry": {"name": "Example"}}
    # No cookie and no trusted origin: the cross-site check fires first (origin_forbidden).
    assert client.post("/api/jobs/single", json=body).status_code == 403
    # A trusted origin but still no cookie: the missing session is refused.
    assert client.post("/api/jobs/single", json=body, headers={"origin": ORIGIN}).status_code == 401

    headers = {"idempotency-key": "unit-key-01", "origin": ORIGIN, **cookie(_token())}
    assert (
        client.post(
            "/api/jobs/single", json=body, headers={**headers, "origin": "https://other.invalid"}
        ).status_code
        == 403
    )

    monkeypatch.setattr(CloudJobStore, "usage", lambda self: {})
    caps = client.get("/api/capabilities", headers=headers).json()
    assert caps["matching"]["splink"]["available"] and caps["fusion"]["tuned"]["available"]
    assert not caps["matching"]["jev"]["available"] and not caps["fusion"]["calibrated"]["available"]


def test_public_demo_uses_fixed_synthetic_data_even_with_a_request_body(public, monkeypatch):
    monkeypatch.setattr(CloudJobStore, "usage", lambda self: {})
    stored = Mock()
    stored.model_dump.return_value = {"state": "queued"}
    create = Mock(return_value=(stored, True))
    monkeypatch.setattr(CloudJobStore, "create_job", create)
    client = TestClient(create_app(replace(public, cloud_jev_enabled=True)))
    headers = {"idempotency-key": "unit-demo-key", "origin": ORIGIN, **cookie(_token())}
    endpoint = "/api/jobs/demo/jev"
    caps = client.get("/api/capabilities", headers=headers).json()
    assert caps["jev_demo"] and caps["matching"]["jev"]["available"] and caps["fusion"]["jev"]["available"]
    assert client.post(endpoint, headers={**headers, "origin": "https://other.invalid"}).status_code == 403
    reply = client.post(endpoint, headers=headers, json={"entry": {"name": "Private record"}})
    assert reply.status_code == 201
    fixture = Path(__file__).resolve().parents[4] / "docs/shared_formats/examples/jev_demo_upload.csv"
    assert create.call_args.kwargs["csv_bytes"] == fixture.read_bytes()
    columns = fixture.read_text().splitlines()[0].split(",")
    spec = create.call_args.kwargs["spec"]
    assert "benchmark" not in spec  # Older submissions have the same request digest on replay.
    assert spec["mappings"] == [{"source_column": column, "target_column": column} for column in columns]
    assert (spec["source_name"], spec["matching_method"], spec["fusion_method"]) == ("jev_demo", "jev", "jev")
    disabled = TestClient(create_app(public))
    assert disabled.post(endpoint, headers=headers).status_code == 503
    body = {"entry": {"name": "Microsoft"}, "matching_method": "jev"}
    assert disabled.post("/api/jobs/single", headers=headers, json=body).status_code == 503
    assert create.call_count == 1


@pytest.mark.parametrize(
    "matching,fusion", [("splink", "tuned"), ("jev", "tuned"), ("splink", "jev"), ("jev", "jev")]
)
def test_public_company_methods_use_the_configured_benchmark(public, monkeypatch, matching, fusion):
    status = Mock()
    status.model_dump.return_value = {"state": "queued"}
    create = Mock(return_value=(status, True))
    monkeypatch.setattr(CloudJobStore, "create_job", create)
    client = TestClient(create_app(replace(public, cloud_jev_enabled=True, jev_max_rows=2)))
    headers = {"idempotency-key": "company-job-01", "origin": ORIGIN, **cookie(_token())}
    methods = {"matching_method": matching, "fusion_method": fusion}
    single = {"entry": {"name": "Microsoft"}, **methods}
    assert client.post("/api/jobs/single", json=single, headers=headers).status_code == 201
    expected = "configured" if "jev" in (matching, fusion) else None
    assert create.call_args.kwargs["spec"].get("benchmark") == expected
    assert b"Microsoft" in create.call_args.kwargs["csv_bytes"]
    assert (
        client.post("/api/jobs/single", json={**single, "benchmark": "sample"}, headers=headers).status_code
        == 422
    )

    columns = [{"source_column": col, "target_column": col} for col in ("id", "name")]
    spec = {"source_name": "jev_demo", "mappings": columns, **methods}

    def batch(csv):
        return client.post(
            "/api/jobs/batch",
            files={"file": ("companies.csv", csv, "text/csv")},
            data={"spec": json.dumps(spec)},
            headers=headers,
        )

    data = b"id,name\n1,Microsoft\n2,IBM\n"
    assert batch(data).status_code == 201
    assert create.call_args.kwargs["spec"].get("benchmark") == expected
    assert create.call_args.kwargs["csv_bytes"] == data
    response = batch(data + b"3,Adobe\n")
    assert response.status_code == (503 if expected else 201)
    if expected:
        assert "at most 2 rows" in response.text
        assert create.call_count == 2


def test_only_the_owner_reads_an_unexpired_job(public, monkeypatch):
    # The demo window is open and the job is unexpired, so the ownership check is the only thing that can
    # hide it. The subject is the SHA-256 of the browser token.
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    handles = Mock(spec=CloudHandles)
    db = handles.firestore.return_value
    owner = hashlib.sha256(_token().encode()).hexdigest()
    jobs = {
        "a" * 16: {
            "jobId": "a" * 16,
            "ownerSubject": owner,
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
    store = CloudJobStore(public, handles)
    assert store.status("a" * 16, owner) is not None
    assert store.status("a" * 16, "someone-else") is None


def test_expired_jobs_are_hidden_even_from_the_owner(public):
    handles = Mock(spec=CloudHandles)
    ref = handles.firestore.return_value.collection.return_value.document.return_value
    snap = ref.get.return_value
    snap.to_dict.return_value = {
        "ownerSubject": "owner",
        "expiresAt": datetime.now(UTC) - timedelta(seconds=1),
    }
    store = CloudJobStore(public, handles)
    assert store.status("a" * 16, "owner") is None


def test_submission_keys_are_scoped_to_browser_subjects():
    assert submission_digest("a", "same-key") != submission_digest("b", "same-key")

    assert submission_digest("雪", "key") == hashlib.sha256('["雪","key"]'.encode()).hexdigest()


def test_cloud_configuration_requires_expiry_not_iap(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_JOB_REGION": "us-central1",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="TM_DEMO_ENDS_AT is required"):
        load_settings()


def test_cloud_configuration_requires_each_named_backend(monkeypatch):
    base = {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_DEMO_ENDS_AT": "2030-01-01T00:00:00Z",
        "TM_JOBS_ENABLED": "true",
    }
    for missing in ("TM_CLOUD_BUCKET", "TM_CLOUD_DATABASE", "TM_CLOUD_JOB_NAME", "TM_JOBS_ENABLED"):
        env = dict(base)
        env.pop(missing, None)
        env["TM_JOBS_ENABLED"] = "false" if missing == "TM_JOBS_ENABLED" else "true"
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match="cloud backend needs"):
            load_settings()


def test_cloud_configuration_rejects_an_untimed_and_a_misregion_demo(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_TRUSTED_ORIGINS": ORIGIN,
        "TM_JOBS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("TM_DEMO_ENDS_AT", "2030-01-01T00:00:00")  # no timezone
    with pytest.raises(ValueError, match="timezone"):
        load_settings()
    monkeypatch.setenv("TM_DEMO_ENDS_AT", "2030-01-01T00:00:00Z")
    monkeypatch.setenv("TM_CLOUD_JOB_REGION", "us-east1")
    with pytest.raises(ValueError, match="TM_CLOUD_JOB_REGION"):
        load_settings()


def test_cloud_configuration_rejects_non_https_origins(monkeypatch):
    for name, value in {
        "TM_CLOUD_PROJECT": "demo",
        "TM_CLOUD_BUCKET": "bucket",
        "TM_CLOUD_JOB_NAME": "projects/demo/locations/us-central1/jobs/run",
        "TM_CLOUD_TRUSTED_ORIGINS": "http://jobs.example.org,https://jobs.example.org/path",
        "TM_JOBS_ENABLED": "true",
        "TM_DEMO_ENDS_AT": "2030-01-01T00:00:00Z",
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="https:// origins"):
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
        "TM_DEMO_ENDS_AT": "2030-01-01T00:00:00Z",
        "TM_CLOUD_MAX_EXECUTIONS": "30",
    }.items():
        monkeypatch.setenv(name, value)
    s = load_settings()
    assert s.cloud_job_name == "projects/demo/locations/us-central1/jobs/run"
    assert s.cloud_job_region == "us-central1"
    assert s.cloud_max_executions == 30
    assert s.cloud_trusted_origins == (ORIGIN,)


def test_same_submission_recovers_after_input_upload_failure(public, monkeypatch):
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
    store = CloudJobStore(public, handles)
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
    rows["active"]["dispatches"] = public.cloud_max_executions
    rows[first.job_id]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(CloudError, match="quota_exceeded"):
        store.create_job(**params)
    assert handles.jobs.return_value.run_job.call_count == 2


def _fake_firestore(monkeypatch, public):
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
    return CloudJobStore(public, handles), rows, handles


@pytest.mark.parametrize("dispatches", [0, 30])
def test_a_get_never_dispatches_paid_work(public, monkeypatch, dispatches):
    store, rows, handles = _fake_firestore(monkeypatch, public)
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


def test_an_expired_lease_is_reconciled_to_worker_lost(public, monkeypatch):
    store, rows, handles = _fake_firestore(monkeypatch, public)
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
def test_a_replay_after_the_demo_closes_returns_the_job(public, monkeypatch, state):
    store, rows, handles = _fake_firestore(monkeypatch, public)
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
    closed = replace(public, demo_ends_at=(now - timedelta(hours=1)).isoformat())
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
def test_reserve_rejects_when_either_quota_counter_is_full(public, monkeypatch, counter):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, public)
    rows["active"] = {counter: public.cloud_max_executions}
    with pytest.raises(CloudError, match="quota_exceeded"):
        store.create_job(
            subject="owner",
            key="stable-002",
            job_id="b" * 16,
            spec={"source_name": "example", "n_rows": 1},
            csv_bytes=b"id,name\n1,Example\n",
        )
    assert rows == {"active": {counter: public.cloud_max_executions}}
    handles.bucket.assert_not_called()
    handles.jobs.assert_not_called()


def test_cloud_status_reports_no_retry(public, monkeypatch):
    store, rows, _handles = _fake_firestore(monkeypatch, public)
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


def test_page_filters_by_state_and_sorts_newest_first(public, monkeypatch):
    store, rows, _handles = _fake_firestore(monkeypatch, public)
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
def test_uncertain_and_refused_launch_keep_the_same_submission(public, monkeypatch, refusal):
    from google.api_core import exceptions
    from google.api_core.exceptions import ServiceUnavailable

    refused = getattr(exceptions, refusal)

    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, public)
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


@pytest.fixture
def on_gke(public):
    return replace(
        public, cloud_job_name="", k8s_job_template="/config/job.json", k8s_job_namespace="ms4-jobs"
    )


K8S_PARAMS = dict(
    subject="owner",
    key="k8s-key-123",
    job_id="d" * 16,
    spec={"source_name": "sample", "n_rows": 1},
    csv_bytes=b"id,name\n1,Example\n",
)


def test_an_invalid_kubernetes_job_name_does_not_charge_dispatch(on_gke, monkeypatch):
    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    with pytest.raises(ValueError, match="valid Kubernetes name"):
        store.create_job(**(K8S_PARAMS | {"job_id": "bad_ID"}))
    assert rows["active"] == {"reserved": 1}
    assert rows["bad_ID"]["dispatchCount"] == 0
    handles.dispatcher.assert_not_called()


def test_a_confirmed_kubernetes_job_marks_the_launch(on_gke, monkeypatch):
    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    dispatch = handles.dispatcher.return_value.dispatch
    dispatch.return_value = "confirmed"
    status, created = store.create_job(**K8S_PARAMS)
    assert created and status.state == "queued"
    dispatch.assert_called_once_with("d" * 16, 1)
    assert rows["d" * 16]["dispatchConfirmed"] is True
    assert rows["active"]["dispatches"] == 1
    handles.jobs.assert_not_called()


def test_a_refused_kubernetes_job_refunds_the_budget(on_gke, monkeypatch):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    dispatch = handles.dispatcher.return_value.dispatch
    dispatch.side_effect = ["refused", "confirmed"]
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    assert rows["active"]["dispatches"] == 0
    assert rows["d" * 16]["dispatchConfirmed"] is False
    # The refunded slot can be used again at once, as the next attempt.
    store.create_job(**K8S_PARAMS)
    assert [c.args for c in dispatch.call_args_list] == [("d" * 16, 1), ("d" * 16, 2)]
    assert rows["active"]["dispatches"] == 1 and rows["d" * 16]["dispatchConfirmed"] is True


def test_an_uncertain_kubernetes_job_stays_charged(on_gke, monkeypatch):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    dispatch = handles.dispatcher.return_value.dispatch
    dispatch.side_effect = ["uncertain", "confirmed"]
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    assert rows["active"]["dispatches"] == 1
    assert rows["d" * 16]["dispatchConfirmed"] is False
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**K8S_PARAMS)
    assert dispatch.call_count == 1
    # Still pending just inside the 12-minute grace period.
    rows["d" * 16]["nextDispatchAt"] = datetime.now(UTC) + timedelta(seconds=30)
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**K8S_PARAMS)
    assert dispatch.call_count == 1
    # Only the grace logic starts a new attempt.
    rows["d" * 16]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    store.create_job(**K8S_PARAMS)
    assert dispatch.call_args.args == ("d" * 16, 2)
    assert rows["active"] == {"reserved": 1, "dispatches": 2}
    assert rows["d" * 16]["dispatchConfirmed"] is True


def _k8s_store(on_gke, monkeypatch, failure):
    """A store whose dispatcher is the real KubernetesDispatcher over a mocked BatchV1Api."""
    from kubernetes import client

    from trustmerge_api.jobs.k8s_dispatch import KubernetesDispatcher, load_job_template

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    template = load_job_template(RENDERED_JOB, "ms4-jobs")
    api = Mock(spec=client.BatchV1Api)
    api.create_namespaced_job.side_effect = failure
    handles.dispatcher.return_value = KubernetesDispatcher(template, "ms4-jobs", api=api)
    return store, rows, api


@pytest.mark.parametrize(("status", "reason"), [(429, "TooManyRequests"), (422, "Invalid")])
def test_a_kubernetes_refusal_refunds_one_dispatch_and_allows_an_immediate_replay(
    on_gke, monkeypatch, status, reason
):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, api = _k8s_store(on_gke, monkeypatch, [ApiException(status=status, reason=reason), Mock()])
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    row = rows["d" * 16]
    assert rows["active"] == {"reserved": 1, "dispatches": 0}  # reserved is never refunded
    assert row["dispatchConfirmed"] is False and row["nextDispatchAt"] <= datetime.now(UTC)
    status_, created = store.create_job(**K8S_PARAMS)
    assert not created and status_.state == "queued"
    names = [c.kwargs["body"]["metadata"]["name"] for c in api.create_namespaced_job.call_args_list]
    assert names == [f"ms4-{'d' * 16}-1", f"ms4-{'d' * 16}-2"]
    assert rows["active"] == {"reserved": 1, "dispatches": 1}
    assert row["dispatchConfirmed"] is True


@pytest.mark.parametrize(
    "failure",
    [
        ApiException(status=401, reason="Unauthorized"),
        ApiException(status=503, reason="Unavailable"),
        ApiException(status=0, reason="SSLError"),  # how the client reports a TLS failure
        ReadTimeoutError(None, "/apis", "read timed out"),
        TimeoutError("timed out"),
    ],
    ids=["401", "503", "tls", "read-timeout", "timeout"],
)
def test_an_uncertain_kubernetes_reply_stays_charged_for_the_grace_period(on_gke, monkeypatch, failure):
    from trustmerge_api.jobs.cloud import DISPATCH_GRACE, CloudError

    store, rows, api = _k8s_store(on_gke, monkeypatch, failure)
    before = datetime.now(UTC)
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    row = rows["d" * 16]
    assert rows["active"] == {"reserved": 1, "dispatches": 1}
    assert row["dispatchConfirmed"] is False and row["nextDispatchAt"] >= before + DISPATCH_GRACE
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**K8S_PARAMS)
    assert api.create_namespaced_job.call_count == 1


def _refusal_after(rows, change):
    def dispatch(job_id, attempt):
        change(rows[job_id])
        return "refused"

    return dispatch


@pytest.mark.parametrize(
    ("label", "change"),
    [
        # Another API process already moved to the next attempt.
        ("stale attempt", lambda row: row.update(dispatchCount=2)),
        # The worker already claimed the job.
        ("changed state", lambda row: row.update(state="running")),
        # A refund for this attempt is already written (e.g. a lost commit reply).
        (
            "already refunded",
            lambda row: row.update(dispatchConfirmed=False, nextDispatchAt=datetime.now(UTC)),
        ),
    ],
)
def test_a_refusal_refunds_only_the_current_unrefunded_attempt(on_gke, monkeypatch, label, change):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    handles.dispatcher.return_value.dispatch.side_effect = _refusal_after(rows, change)
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    assert rows["active"] == {"reserved": 1, "dispatches": 1}, label


def test_a_failed_refund_write_leaves_the_attempt_charged(on_gke, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    tx = handles.firestore.return_value.transaction.return_value

    def refuse_then_fail_writes(job_id, attempt):
        tx.update.side_effect = ServiceUnavailable("write lost")
        return "refused"

    handles.dispatcher.return_value.dispatch.side_effect = refuse_then_fail_writes
    with pytest.raises(ServiceUnavailable):
        store.create_job(**K8S_PARAMS)
    assert rows["active"] == {"reserved": 1, "dispatches": 1}
    assert rows["d" * 16]["dispatchConfirmed"] is False
    assert rows["d" * 16]["nextDispatchAt"] > datetime.now(UTC)
    with pytest.raises(CloudError, match="dispatch_pending"):
        store.create_job(**K8S_PARAMS)
    assert handles.dispatcher.return_value.dispatch.call_count == 1


def test_no_kubernetes_job_is_created_after_the_demo_cutoff(on_gke, monkeypatch):
    from trustmerge_api.jobs.cloud import CloudError

    store, rows, handles = _fake_firestore(monkeypatch, on_gke)
    dispatch = handles.dispatcher.return_value.dispatch
    dispatch.return_value = "uncertain"
    with pytest.raises(CloudError, match="transient"):
        store.create_job(**K8S_PARAMS)
    rows["d" * 16]["nextDispatchAt"] = datetime.now(UTC) - timedelta(seconds=1)
    store.demo_ends_at = datetime.now(UTC) - timedelta(seconds=1)
    # A new submission is refused before anything is reserved.
    with pytest.raises(CloudError, match="demo_closed"):
        store.create_job(**(K8S_PARAMS | {"key": "k8s-key-new", "job_id": "e" * 16}))
    assert "e" * 16 not in rows
    # A replay of the queued job returns its status without a new attempt.
    status, created = store.create_job(**K8S_PARAMS)
    assert not created and status.state == "queued"
    # A dispatch that races the cutoff is refused before it is charged.
    with pytest.raises(CloudError, match="demo_closed"):
        store._mark_ready_and_dispatch("d" * 16)
    assert dispatch.call_count == 1
    assert rows["active"] == {"reserved": 1, "dispatches": 1}
    assert rows["d" * 16]["dispatchCount"] == 1


def test_handles_load_the_job_template_once_at_startup(on_gke, tmp_path):
    from trustmerge_api.jobs.k8s_dispatch import KubernetesDispatcher

    template = json.loads(RENDERED_JOB.read_text())
    path = tmp_path / "job.json"
    path.write_text(json.dumps(template))
    handles = CloudHandles(replace(on_gke, k8s_job_template=str(path)))
    path.unlink()
    dispatcher = handles.dispatcher()
    assert isinstance(dispatcher, KubernetesDispatcher)
    assert (dispatcher.template, dispatcher.namespace) == (template, "ms4-jobs")
    with pytest.raises(ValueError, match="TM_K8S_JOB_TEMPLATE"):
        CloudHandles(on_gke)  # /config/job.json does not exist here
    fake = Mock()
    assert CloudHandles(on_gke, dispatcher=fake).dispatcher() is fake
    with pytest.raises(RuntimeError, match="TM_K8S_JOB_TEMPLATE"):
        CloudHandles(replace(on_gke, k8s_job_template="")).dispatcher()


@pytest.mark.parametrize(
    ("template_ns", "settings_ns", "ok"),
    [
        ("ms4-jobs", "ms4-jobs", True),
        (None, "other-jobs", True),
        ("ms4-jobs", "other-jobs", False),
    ],
)
def test_the_app_checks_the_template_namespace_at_startup(on_gke, tmp_path, template_ns, settings_ns, ok):
    template = json.loads(RENDERED_JOB.read_text())
    if template_ns is None:
        del template["metadata"]["namespace"]
    path = tmp_path / "job.json"
    path.write_text(json.dumps(template))
    settings = replace(on_gke, k8s_job_template=str(path), k8s_job_namespace=settings_ns)
    if ok:
        app = create_app(settings)
        assert app.state.services.cloud_handles.dispatcher().namespace == settings_ns
    else:
        with pytest.raises(ValueError, match=r"metadata\.namespace must be unset or other-jobs"):
            create_app(settings)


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


def test_acknowledgment_outage_preserves_the_accepted_launch(public, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    store, rows, handles = _fake_firestore(monkeypatch, public)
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


# ---------- browser identity ----------

STALE_IAP_HEADER = "X-Goog-IAP-JWT-Assertion"


def test_browser_scopes_are_isolated(public, monkeypatch):
    """Different cookies give different owners; a credential header is ignored entirely."""
    from trustmerge_api.jobs.models import JobPage, JobStatus

    client = TestClient(create_app(public))
    jobs_by_owner: dict[str, list[str]] = {}

    def make_status(job_id: str) -> JobStatus:
        return JobStatus(
            job_id=job_id,
            input_kind="single",
            source_name="single_entry",
            filename=None,
            n_rows=1,
            matching_method="splink",
            fusion_method="tuned",
            state="queued",
            stage="queued",
            chunks={"total": 0, "queued": 0, "running": 0, "succeeded": 0, "failed": 0, "skipped": 0},
            created_at=datetime.now(UTC),
            started_at=None,
            finished_at=None,
            run_id=None,
            retry_of=None,
            retry_available=False,
            error=None,
        )

    class FakeStore:
        def __init__(self, settings, handles):
            pass

        def usage(self):
            return {}

        def demo_open(self):
            return True

        def create_job(self, *, subject, key, job_id, spec, csv_bytes):
            jobs_by_owner.setdefault(subject, []).append(job_id)
            return make_status(job_id), True

        def page(self, limit, offset, state, subject):
            return JobPage(items=[], total=len(jobs_by_owner.get(subject, [])))

        def status(self, job_id, subject):
            if job_id in jobs_by_owner.get(subject, []):
                return make_status(job_id)
            return None

    monkeypatch.setattr("trustmerge_api.jobs.cloud_routes.CloudJobStore", FakeStore)

    alice, bob = _token(), _token()
    headers = {"idempotency-key": "key-scope-xyz", "origin": ORIGIN}
    # A stale sign-in assertion must not grant access to anything.
    assert (
        client.post(
            "/api/jobs/single",
            json={"entry": {"name": "Acme"}},
            headers=headers | {STALE_IAP_HEADER: "junk"},
        ).status_code
        == 401
    )

    body = {"entry": {"name": "Acme"}}
    reply = client.post("/api/jobs/single", json=body, headers=headers | cookie(alice))
    assert reply.status_code == 201
    alice_job = reply.json()["job_id"]

    # Alice sees the job; Bob sees an empty list and a 404 for the same id.
    assert client.get("/api/jobs", headers=cookie(alice)).json()["total"] == 1
    assert client.get("/api/jobs", headers=cookie(bob)).json()["total"] == 0
    assert client.get(f"/api/jobs/{alice_job}", headers=cookie(alice)).status_code == 200
    assert client.get(f"/api/jobs/{alice_job}", headers=cookie(bob)).status_code == 404


def test_missing_and_invalid_cookie_yield_no_subject(public):
    client = TestClient(create_app(public))
    body = {"entry": {"name": "Acme"}}
    headers = {"origin": ORIGIN, "idempotency-key": "key-invalid-01"}
    assert client.post("/api/jobs/single", json=body, headers=headers).status_code == 401
    for bad in (_token() + "x", _token()[:-1], "abc", "!@#$%^&*()" + "A" * 30, ""):
        with_bad = cookie(bad)
        assert client.post("/api/jobs/single", json=body, headers=headers | with_bad).status_code == 401


def test_capabilities_starts_one_session_on_a_same_origin_fetch(public, monkeypatch):
    monkeypatch.setattr(CloudJobStore, "usage", lambda self: {})
    client = TestClient(create_app(public), base_url=ORIGIN)
    cross_site = client.get("/api/capabilities", headers={"sec-fetch-site": "cross-site"})
    assert cross_site.status_code == 200 and "set-cookie" not in cross_site.headers
    reply = client.get("/api/capabilities", headers={"sec-fetch-site": "same-origin"})
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    set_cookie = reply.headers["set-cookie"].lower()
    for attr in ("secure", "httponly", "samesite=strict", "path=/", f"max-age={MAX_AGE_SECONDS}"):
        assert attr in set_cookie
    assert "domain=" not in set_cookie
    token = client.cookies.get(COOKIE_NAME)
    assert token and len(token) == 43 and token not in reply.text
    assert "set-cookie" not in client.get("/api/capabilities").headers


def test_visitor_without_cookie_has_no_jobs(public):
    client = TestClient(create_app(public), base_url=ORIGIN)
    jobs = client.get("/api/jobs")
    assert jobs.json() == {"items": [], "total": 0}
    assert jobs.headers["cache-control"] == "no-store"
    assert client.get("/api/jobs/" + "a" * 16).status_code == 404
