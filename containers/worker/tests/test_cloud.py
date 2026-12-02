from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import jsonschema
import pytest
from google.cloud import firestore

from tm_worker.cloud import JobUnavailable, claim, finish, jev_demo_settings, stage_inputs

NOW = datetime.now(UTC)
JOB = "0123456789abcdef"


def record(**changes):
    ref = Mock(spec=firestore.DocumentReference)
    ref.id = JOB
    ref.get.return_value.to_dict.return_value = {
        "jobId": JOB,
        "rootCreatedAt": NOW,
        "sourceName": "upload",
        "state": "queued",
        "inputsReady": True,
        "expiresAt": NOW + timedelta(days=2),
        **changes,
    }
    return ref


def test_claim_checks_expiry_before_adopting_success():
    tx = Mock()
    with pytest.raises(JobUnavailable):
        claim.to_wrap(tx, record(state="succeeded", expiresAt=NOW), "next", NOW + timedelta(days=3))
    assert claim.to_wrap(tx, record(state="succeeded"), "next", NOW + timedelta(days=3)) is None
    tx.update.assert_not_called()


def test_ready_job_can_be_claimed_but_a_live_lease_blocks_duplicate_work():
    end = NOW + timedelta(minutes=1)
    tx = Mock()
    ref = record()
    claim.to_wrap(tx, ref, "first", end)
    update = tx.update.call_args.args[1]
    assert (update["attemptId"], update["state"], update["leaseUntil"]) == ("first", "running", end)
    with pytest.raises(JobUnavailable):
        claim.to_wrap(tx, record(**update), "second", end)
    with pytest.raises(JobUnavailable):
        claim.to_wrap(tx, record(inputsReady=False), "second", end)


@pytest.mark.parametrize("changes", [{"attemptId": "other"}, {"leaseUntil": NOW}, {"expiresAt": NOW}])
def test_finish_requires_a_current_owned_lease(changes):
    tx = Mock()
    ref = record(
        **({"state": "running", "attemptId": "first", "leaseUntil": NOW + timedelta(minutes=5)} | changes)
    )
    with pytest.raises(JobUnavailable):
        finish.to_wrap(tx, ref, "first", {"state": "succeeded"})
    tx.update.assert_not_called()


def test_reject_large_staged_file_before_downloading(tmp_path):
    bucket = Mock()
    blob = bucket.blob.return_value
    blob.size = 1024 * 1024 + 1
    with pytest.raises(JobUnavailable):
        stage_inputs(bucket, tmp_path / JOB, "upload")
    blob.download_to_filename.assert_not_called()


def test_reclaim_keeps_first_start_and_rejects_incomplete_records():
    tx = Mock()
    first = NOW - timedelta(hours=1)
    original = record(state="running", leaseUntil=NOW, startedAt=first)
    claim.to_wrap(tx, original, "next", NOW + timedelta(days=1))
    assert tx.update.call_args.args[1]["startedAt"] == first
    with pytest.raises(JobUnavailable):
        claim.to_wrap(tx, record(rootCreatedAt=None), "next", NOW + timedelta(days=1))


def test_manifest_pins_files_and_checks_integrity(tmp_path, monkeypatch):
    import hashlib
    import json

    from tm_worker import cloud

    run = tmp_path / "test"
    run.mkdir()
    for name in ("fused.csv", "candidates.csv"):
        (run / name).write_text("x\n")
    (run / "run.json").write_text(json.dumps({"run_id": "test", "added_source": "upload"}))
    blobs = {}

    def get_blob(name):
        b = Mock(name=name)
        b.name = name
        b.generation = 42
        blobs[name] = b
        return b

    bucket = Mock()
    bucket.blob.side_effect = get_blob
    fields = cloud.publish(bucket, "prefix", run, "upload", NOW)
    manifest = blobs["prefix/manifest.json"]
    assert fields["manifestGeneration"] == "42" and fields["manifestPath"] == manifest.name
    data = json.loads(manifest.upload_from_string.call_args.args[0])
    schema = Path(__file__).resolve().parents[3] / "docs/shared_formats/cloud_manifest.schema.json"
    jsonschema.validate(data, json.loads(schema.read_text()), format_checker=jsonschema.FormatChecker())
    assert manifest.upload_from_string.call_args.kwargs["retry"] is None
    assert manifest.upload_from_string.call_args.kwargs["timeout"] == 30
    assert set(data["files"]) == set(cloud.REQUIRED_FILES)
    for name, desc in data["files"].items():
        blob = blobs["prefix/" + name]
        assert blob.upload_from_file.call_args.kwargs["retry"] is None
        assert blob.upload_from_file.call_args.kwargs["timeout"] == 30
        assert blob.custom_time == NOW
        assert blob.upload_from_file.call_args.kwargs["if_generation_match"] == 0
        assert blob.upload_from_file.call_args.kwargs["checksum"] == "crc32c"
        assert desc == {"generation": "42", "sha256": hashlib.sha256((run / name).read_bytes()).hexdigest()}
    monkeypatch.setattr(cloud, "time", Mock(monotonic=Mock(return_value=50)))
    cloud.publish(bucket, "short", run, "upload", NOW, stop_at=55)
    for name in cloud.REQUIRED_FILES:
        assert blobs["short/" + name].upload_from_file.call_args.kwargs["timeout"] == 5
    assert blobs["short/manifest.json"].upload_from_string.call_args.kwargs["timeout"] == 5
    with pytest.raises(JobUnavailable, match="deadline"):
        cloud.publish(bucket, "expired", run, "upload", NOW, stop_at=0)
    monkeypatch.setattr(cloud, "MAX_RESULT_BYTES", 1)
    with pytest.raises(JobUnavailable):
        cloud.publish(bucket, "other", run, "upload", NOW)


def test_staging_failure_marks_job_failed_only_if_still_owned(monkeypatch):
    from tm_worker import cloud

    state = {
        "sourceName": "upload",
        "state": "running",
        "attemptId": "first",
        "leaseUntil": NOW + timedelta(minutes=5),
        "expiresAt": NOW + timedelta(days=1),
        "rootCreatedAt": NOW,
    }
    db = Mock()
    ref = db.collection.return_value.document.return_value
    ref.get.return_value.to_dict.return_value = state
    monkeypatch.setattr(cloud, "claim", lambda *a: state)
    monkeypatch.setattr(cloud.uuid, "uuid4", lambda: Mock(hex="first"))
    monkeypatch.setattr(cloud, "finish", cloud.finish.to_wrap)
    monkeypatch.setattr(cloud, "stage_inputs", Mock(side_effect=JobUnavailable("bad spec")))
    tx = db.transaction.return_value
    with pytest.raises(JobUnavailable):
        cloud.execute(Mock(), db, Mock(), JOB, state["expiresAt"])
    assert tx.update.call_args.args[1]["errorCode"] == "ingestion_failed"
    tx.reset_mock()
    state["attemptId"] = "winner"
    with pytest.raises(JobUnavailable):
        cloud.execute(Mock(), db, Mock(), JOB, state["expiresAt"])
    tx.update.assert_not_called()


def test_invalid_cloud_config_never_creates_a_client(monkeypatch):
    from tm_worker import cloud

    client = Mock()
    monkeypatch.setattr(cloud.firestore, "Client", client)
    for bad in ({"TM_CLOUD_JOB_ID": "invalid"}, {"TM_DEMO_ENDS_AT": "2020-01-01T00:00:00Z"}):
        env = {
            "TM_CLOUD_PROJECT": "demo",
            "TM_CLOUD_DATABASE": "test",
            "TM_CLOUD_BUCKET": "test",
            "TM_CLOUD_JOB_ID": JOB,
            "TM_DEMO_ENDS_AT": "2099-01-01T00:00:00Z",
        } | bad
        assert cloud.run_cloud(Mock(), env) == 1
    client.assert_not_called()


@pytest.mark.parametrize(("lease_seconds", "expected_deadline"), [(900, 650), (210, 310)])
def test_cloud_budget_includes_startup_and_reserves_publication(
    monkeypatch, tmp_path, lease_seconds, expected_deadline
):
    from tm_worker import cloud

    state = {"leaseUntil": NOW + timedelta(seconds=lease_seconds), "rootCreatedAt": NOW, "sourceName": "demo"}
    monkeypatch.setattr(cloud, "datetime", Mock(now=Mock(return_value=NOW)))
    monkeypatch.setattr(cloud, "time", Mock(monotonic=Mock(return_value=100)))
    monkeypatch.setattr(cloud, "claim", Mock(return_value=state))
    monkeypatch.setattr(cloud, "stage_inputs", Mock())
    monkeypatch.setattr(cloud, "require_lease", Mock())
    compute = Mock(return_value=tmp_path)
    publish = Mock(return_value={})
    monkeypatch.setattr(cloud, "run_once", compute)
    monkeypatch.setattr(cloud, "publish", publish)
    monkeypatch.setattr(cloud, "finish", Mock())
    cloud.execute(Mock(), Mock(), Mock(), JOB, NOW + timedelta(days=1), task_start=80)
    assert compute.call_args.kwargs["stop_at"] == expected_deadline - 120
    assert publish.call_args.kwargs["stop_at"] == expected_deadline - 10


def test_jev_demo_refuses_uploaded_records_before_loading_a_key(tmp_path, monkeypatch):
    from tm_worker import cloud

    (tmp_path / "input").mkdir()
    (tmp_path / "input/upload.csv").write_bytes(b"id,name,country\ndemo,Private Company,Canada\n")
    adc = Mock()
    monkeypatch.setattr(cloud.google.auth, "default", adc)
    spec = {
        "source_name": "jev_demo",
        "input_kind": "single",
        "matching_method": "jev",
        "fusion_method": "jev",
        "mappings": [{"source_column": col, "target_column": col} for col in ("id", "name", "country")],
    }
    with pytest.raises(JobUnavailable, match="built-in synthetic company"):
        jev_demo_settings(Mock(), tmp_path, spec)
    adc.assert_not_called()
