"""Stage accepted inputs and reserve bounded Cloud Run or Kubernetes executions in Firestore."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from google.api_core import exceptions as gcp_exceptions
from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore, storage
from google.cloud.firestore_v1 import Client as FirestoreClient
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud.run_v2 import JobsClient
from google.cloud.run_v2.types import RunJobRequest

from ..config import Settings
from .k8s_dispatch import JobDispatcher, KubernetesDispatcher, job_name, load_job_template
from .models import JobError, JobPage, JobState, JobStatus

logger = logging.getLogger("trustmerge.api")

DEMO_RETENTION_DAYS = 30
DISPATCH_GRACE = timedelta(minutes=12)
QUOTA_KEY = "active"

# The next owner status read marks an unclaimed job failed after this grace period.
STALE_QUEUED_GRACE = timedelta(hours=1)


class CloudError(Exception):
    """The cloud backend refused or could not serve the request; `code` is a short token the routes map."""


def parse_demo_ends_at(value: str) -> datetime | None:
    """TM_DEMO_ENDS_AT as an aware UTC datetime, or None when unset."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def submission_digest(subject: str, key: str) -> str:
    """Hash the canonical subject/key pair specified by the demo storage contract."""
    payload = json.dumps([subject, key], separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_to_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    return value.to_datetime() if hasattr(value, "to_datetime") else None


def _ts_sort(value: Any) -> float:
    dt = _ts_to_datetime(value)
    return dt.timestamp() if dt else 0.0


def _error_from_job(data: dict[str, Any]) -> JobError | None:
    if data.get("state") != "failed" or not data.get("errorCode"):
        return None
    return JobError(code=data["errorCode"], message=(data.get("errorMessage") or "")[:500])


def _seconds(moment: datetime) -> int:
    """A datetime truncated to whole seconds, for comparing with GCS Custom-Time (second precision)."""
    return int(moment.timestamp())


class CloudHandles:
    """Creates the Google clients on first use, so the API still starts without credentials in Redis mode."""

    def __init__(self, settings: Settings, dispatcher: JobDispatcher | None = None):
        self.settings = settings
        self._firestore: FirestoreClient | None = None
        self._storage: storage.Client | None = None
        self._jobs: JobsClient | None = None
        self._lock = threading.Lock()
        # The Job template is read and checked once, at startup.
        if dispatcher is None and settings.k8s_job_template:
            template = load_job_template(settings.k8s_job_template, settings.k8s_job_namespace)
            dispatcher = KubernetesDispatcher(template, settings.k8s_job_namespace)
        self._dispatcher = dispatcher

    def firestore(self) -> FirestoreClient:
        with self._lock:
            if self._firestore is None:
                self._firestore = firestore.Client(
                    project=self.settings.cloud_project, database=self.settings.cloud_database
                )
            return self._firestore

    def storage(self) -> storage.Client:
        with self._lock:
            if self._storage is None:
                self._storage = storage.Client(project=self.settings.cloud_project)
            return self._storage

    def jobs(self) -> JobsClient:
        with self._lock:
            if self._jobs is None:
                endpoint = f"{self.settings.cloud_job_region}-run.googleapis.com"
                self._jobs = JobsClient(client_options={"api_endpoint": endpoint})
            return self._jobs

    def dispatcher(self) -> JobDispatcher:
        if self._dispatcher is None:
            raise RuntimeError("TM_K8S_JOB_TEMPLATE is not set")
        return self._dispatcher

    def bucket(self) -> storage.Bucket:
        return self.storage().bucket(self.settings.cloud_bucket)


class CloudJobStore:
    """Private Firestore and Cloud Storage state for browser-owned jobs."""

    def __init__(self, settings: Settings, handles: CloudHandles):
        self.settings = settings
        self.handles = handles
        self.demo_ends_at = parse_demo_ends_at(settings.demo_ends_at)

    # -- accessors ----------------------------------------------------------

    def _job_ref(self, job_id: str) -> firestore.DocumentReference:
        return self.handles.firestore().collection("jobs").document(job_id)

    def _submission_ref(self, digest: str) -> firestore.DocumentReference:
        return self.handles.firestore().collection("submissions").document(digest)

    def _quota_ref(self) -> firestore.DocumentReference:
        # Kept in its own collection so the `jobs.expiresAt` TTL policy cannot delete it.
        return self.handles.firestore().collection("quota").document(QUOTA_KEY)

    def bucket(self) -> storage.Bucket:
        return self.handles.bucket()

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def demo_open(self) -> bool:
        return self.demo_ends_at is not None and self._now() < self.demo_ends_at

    # -- reads --------------------------------------------------------------

    def status(self, job_id: str, subject: str | None) -> JobStatus | None:
        ref = self._job_ref(job_id)
        now = self._now()

        def visible(doc):
            return bool(doc and subject and doc.get("ownerSubject") == subject and now < doc["expiresAt"])

        def stale(doc):
            if doc["state"] == "running":
                # The worker sets running, attemptId and leaseUntil in the same Firestore transaction.
                lease = doc.get("leaseUntil")
                return lease is None or lease <= now
            return doc["state"] == "queued" and now >= doc["createdAt"] + STALE_QUEUED_GRACE

        data = ref.get().to_dict()
        if not visible(data):
            return None
        if stale(data):

            @firestore.transactional
            def reconcile(tx):
                current = ref.get(transaction=tx).to_dict()
                if not visible(current):
                    return None
                if stale(current):
                    terminal = {
                        "state": "failed",
                        "finishedAt": now,
                        "errorCode": "worker_lost",
                        "errorMessage": "The worker did not finish this job in time.",
                        "leaseUntil": None,
                    }
                    tx.update(ref, terminal)
                    return {**current, **terminal}
                return current

            data = reconcile(self.handles.firestore().transaction())
        return _job_doc_to_status(data) if data else None

    def usage(self) -> dict[str, int]:
        return self._quota_ref().get(timeout=2, retry=None).to_dict() or {}

    def create_job(
        self,
        *,
        subject: str,
        key: str,
        job_id: str,
        spec: dict[str, Any],
        csv_bytes: bytes,
    ) -> tuple[JobStatus, bool]:
        """Reserve idempotency + job + quota in one transaction, then stage inputs and dispatch.

        Returns ``(status, created)`` where ``created`` is False when the request is a replay of an existing
        submission (the status is that job's). Raises ``CloudError`` for conflicts and closed/quota states.
        """
        now = self._now().replace(microsecond=0)
        digest = submission_digest(subject, key)
        request_digest = hashlib.sha256(
            json.dumps(spec, sort_keys=True).encode() + b"\0" + csv_bytes
        ).hexdigest()
        job_ref = self._job_ref(job_id)
        submission = self._submission_ref(digest)
        quota = self._quota_ref()

        @firestore.transactional
        def reserve(tx: firestore.Transaction) -> tuple[dict[str, Any], bool]:
            previous = submission.get(transaction=tx).to_dict()
            if previous:
                # A replay is answered before the demo-closed check, so the owner can still read the returned
                # job (and recover a lost dispatch below) after the window has ended.
                if previous["requestDigest"] != request_digest:
                    raise CloudError("idempotency_conflict")
                doc = job_ref.get(transaction=tx).to_dict()
                if not doc or doc["ownerSubject"] != subject or self._now() >= doc["expiresAt"]:
                    raise CloudError("job_not_found")
                return doc, False
            if not self.demo_open():
                raise CloudError("demo_closed")
            usage = quota.get(transaction=tx).to_dict() or {}
            reserved = usage.get("reserved", 0)
            dispatched = usage.get("dispatches", 0)
            limit = self.settings.cloud_max_executions
            if reserved >= limit or dispatched >= limit:
                raise CloudError("quota_exceeded")
            expires_at = now + timedelta(days=DEMO_RETENTION_DAYS)
            doc = _job_document(subject, job_id, spec, now, expires_at)
            tx.create(submission, {"jobId": job_id, "requestDigest": request_digest, "expiresAt": expires_at})
            tx.create(job_ref, doc)
            tx.set(quota, {"reserved": firestore.Increment(1)}, merge=True)
            return doc, True

        doc, created = reserve(self.handles.firestore().transaction())
        if doc["state"] == "queued" and self.demo_open():
            if not doc.get("inputsReady"):
                saved_spec = {**spec, "job_id": job_id, "created_at": _utc(doc["createdAt"])}
                self._stage_inputs(job_id, saved_spec, csv_bytes, doc["rootCreatedAt"])
            self._mark_ready_and_dispatch(job_id)
        status = self.status(job_id, subject)
        if status is None:
            raise CloudError("job_not_found")
        return status, created

    def _stage_inputs(self, job_id: str, spec: dict[str, Any], csv_bytes: bytes, created: datetime) -> None:
        content = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
        for name, data in (("spec.json", content), ("upload.csv", csv_bytes)):
            blob = self.bucket().blob(f"jobs/{job_id}/input/{name}")
            # GCS Custom-Time keeps second precision, so round to whole seconds to compare like-for-like
            # on a replay (a truncated read-back would otherwise read as a storage mismatch).
            blob.custom_time = datetime.fromtimestamp(_seconds(created), tz=UTC)
            try:
                blob.upload_from_string(data, if_generation_match=0, timeout=30)
            except gcp_exceptions.PreconditionFailed:
                # A prior attempt might have written either object before losing its response.
                blob.reload(timeout=10)
                stored = _ts_to_datetime(blob.custom_time)
                if (
                    stored is None
                    or _seconds(stored) != _seconds(created)
                    or blob.size != len(data)
                    or blob.download_as_bytes(if_generation_match=blob.generation, timeout=30) != data
                ):
                    raise CloudError("storage_failed") from None

    def _mark_ready_and_dispatch(self, job_id: str) -> None:
        ref, quota = self._job_ref(job_id), self._quota_ref()

        @firestore.transactional
        def reserve_dispatch(tx: firestore.Transaction) -> int | None:
            doc = ref.get(transaction=tx).to_dict()
            now = self._now()
            if now >= doc["expiresAt"]:
                return None
            if doc["state"] != "queued" or now >= doc["createdAt"] + STALE_QUEUED_GRACE:
                return None
            if not self.demo_open():
                raise CloudError("demo_closed")
            if doc.get("nextDispatchAt", now) > now:
                if doc.get("dispatchConfirmed") is False:
                    raise CloudError("dispatch_pending")
                return None
            used = quota.get(transaction=tx).to_dict() or {}
            if used.get("dispatches", 0) >= self.settings.cloud_max_executions:
                raise CloudError("quota_exceeded")
            attempt = doc.get("dispatchCount", 0) + 1
            if self.settings.k8s_job_template:
                job_name(job_id, attempt)  # raises before anything is charged
            tx.update(
                ref,
                {
                    "inputsReady": True,
                    "dispatchConfirmed": False,
                    "nextDispatchAt": now + DISPATCH_GRACE,
                    "dispatchCount": attempt,
                },
            )
            tx.update(quota, {"dispatches": firestore.Increment(1)})
            return attempt

        attempt = reserve_dispatch(self.handles.firestore().transaction())
        if attempt is None:
            return

        @firestore.transactional
        def record_response(tx: firestore.Transaction, confirmed: bool) -> None:
            current = ref.get(transaction=tx).to_dict()
            if current and current["state"] == "queued" and current["dispatchCount"] == attempt:
                fields: dict[str, Any] = {"dispatchConfirmed": confirmed}
                if not confirmed:
                    # A refund sets nextDispatchAt to now, so a second one for this attempt is skipped.
                    if (
                        current.get("dispatchConfirmed") is not False
                        or current["nextDispatchAt"] <= self._now()
                    ):
                        return
                    fields["nextDispatchAt"] = self._now()
                    tx.update(quota, {"dispatches": firestore.Increment(-1)})
                tx.update(ref, fields)

        if self.settings.k8s_job_template:
            outcome = self.handles.dispatcher().dispatch(job_id, attempt)
            if outcome == "refused":
                # As with Cloud Run: refund the attempt; if this write fails it stays charged.
                record_response(self.handles.firestore().transaction(), False)
            if outcome != "confirmed":
                # An uncertain create stays charged and unconfirmed until the grace period ends.
                raise CloudError("transient")
        else:
            self._run_cloud_run_job(job_id, record_response)
        try:
            record_response(self.handles.firestore().transaction(), True)
        except (gcp_exceptions.GoogleAPIError, GoogleAuthError) as exc:
            logger.warning("Could not record the launch acknowledgment (%s)", type(exc).__name__)
        except ValueError as exc:
            if not isinstance(exc.__cause__, gcp_exceptions.Aborted):
                raise
            logger.warning("Could not record the launch acknowledgment after transaction retries")

    def _run_cloud_run_job(self, job_id: str, record_response: Callable[[Any, bool], None]) -> None:
        request = RunJobRequest(
            name=self.settings.cloud_job_name,
            overrides={
                "container_overrides": [{"env": [{"name": "TM_CLOUD_JOB_ID", "value": job_id}]}],
                "task_count": 1,
            },
        )
        try:
            self.handles.jobs().run_job(request=request, retry=None, timeout=15)
        except (
            gcp_exceptions.InvalidArgument,
            gcp_exceptions.PermissionDenied,
            gcp_exceptions.NotFound,
            gcp_exceptions.FailedPrecondition,
            gcp_exceptions.ResourceExhausted,
        ) as exc:
            # If this write fails, the attempt stays charged. The same key can retry after the grace period.
            logger.error("Cloud Run refused an execution (%s)", type(exc).__name__)
            record_response(self.handles.firestore().transaction(), False)
            raise

    # -- listing ------------------------------------------------------------

    def page(self, limit: int, offset: int, state: JobState | None, subject: str) -> JobPage:
        query = (
            self.handles.firestore()
            .collection("jobs")
            .where(filter=FieldFilter("ownerSubject", "==", subject))
        )
        docs = [d.to_dict() for d in query.stream()]
        now = self._now()
        visible = [d for d in docs if isinstance(d.get("expiresAt"), datetime) and now < d["expiresAt"]]

        if state is not None:
            visible = [d for d in visible if d.get("state") == state]
        visible.sort(key=lambda d: _ts_sort(d.get("createdAt")), reverse=True)
        return JobPage(
            items=[_job_doc_to_status(d) for d in visible[offset : offset + limit]], total=len(visible)
        )


def _job_document(
    subject: str, job_id: str, spec: dict[str, Any], created_at: datetime, expires_at: datetime
) -> dict[str, Any]:
    return {
        "jobId": job_id,
        "ownerSubject": subject,
        "state": "queued",
        "stage": "queued",
        "sourceName": spec.get("source_name", ""),
        "inputKind": spec.get("input_kind", "batch"),
        "nRows": int(spec.get("n_rows", 0)),
        "matchingMethod": spec.get("matching_method", "splink"),
        "fusionMethod": spec.get("fusion_method", "tuned"),
        "filename": spec.get("filename"),
        "createdAt": created_at,
        "rootCreatedAt": created_at,
        "expiresAt": expires_at,
        "inputsReady": False,
        "attemptId": None,
        "leaseUntil": None,
        "manifestPath": None,
        "manifestGeneration": None,
        "retryOf": spec.get("retry_of"),
        "retryChildId": None,
        "runId": None,
        "dispatchCount": 0,
    }


def _job_doc_to_status(data: dict[str, Any]) -> JobStatus:
    state = data.get("state", "queued")
    return JobStatus(
        job_id=data["jobId"],
        input_kind=data.get("inputKind", "batch"),
        source_name=data.get("sourceName", ""),
        filename=data.get("filename"),
        n_rows=int(data.get("nRows", 0)),
        matching_method=data.get("matchingMethod", "splink"),
        fusion_method=data.get("fusionMethod", "tuned"),
        state=state if state in ("queued", "running", "succeeded", "failed") else "queued",
        stage=data.get("stage", "queued"),
        chunks={"total": 0, "queued": 0, "running": 0, "succeeded": 0, "failed": 0, "skipped": 0},
        created_at=_ts_to_datetime(data.get("createdAt")) or datetime.min.replace(tzinfo=UTC),
        started_at=_ts_to_datetime(data.get("startedAt")),
        finished_at=_ts_to_datetime(data.get("finishedAt")),
        run_id=f"job-{data['jobId']}" if state == "succeeded" and data.get("runId") else None,
        retry_of=data.get("retryOf"),
        retry_available=False,
        error=_error_from_job(data),
    )


def run_in_cloud(settings: Settings) -> bool:
    return bool(settings.cloud_project)
