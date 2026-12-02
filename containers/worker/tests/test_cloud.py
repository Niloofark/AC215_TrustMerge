from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from tm_worker.cloud import JobUnavailable, claim, finish, stage_inputs

NOW = datetime.now(UTC)
JOB = "0123456789abcdef"


def record(**changes):
    ref = Mock(spec=firestore.DocumentReference)
    ref.id = JOB
    ref.get.return_value.to_dict.return_value = {
        "jobId": JOB,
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
