"""Read a browser's immutable cloud result and keep its review decisions in Firestore."""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any, Unpack

from google.api_core.exceptions import Aborted, GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore, storage
from requests import RequestException

from ..reviews import ReviewFields, ReviewLogFull, as_decision, review_record
from ..runs import RUN_FILES, RUN_ID_PATTERN, InvalidRun, Run, RunNotFound, load_run
from ..schema import TargetAttribute
from .cloud import CloudHandles, submission_digest

RESULT_ID = re.compile(r"job-([0-9a-f]{16})")
OBJECT_GENERATION = re.compile(r"[1-9][0-9]{0,19}")
REQUIRED = {"fused.csv", "candidates.csv", "run.json"}
MAX_RESULT_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024
MAX_REVIEW_BYTES = 256 * 1024


class CloudResultUnavailable(Exception):
    """The cloud store could not read or write a result."""


@contextmanager
def cloud_io() -> Iterator[None]:
    try:
        yield
    except (GoogleAPIError, GoogleAuthError, RequestException, TimeoutError) as exc:
        raise CloudResultUnavailable from exc
    except ValueError as exc:
        if not isinstance(exc.__cause__, Aborted):
            raise
        raise CloudResultUnavailable from exc


def is_owned_result(row: dict[str, Any] | None, subject: str) -> bool:
    return bool(
        row
        and row.get("ownerSubject") == subject
        and row.get("state") == "succeeded"
        and isinstance(row.get("expiresAt"), datetime)
        and row["expiresAt"] > datetime.now(UTC)
    )


def generation(raw: Any) -> int:
    if not isinstance(raw, str) or not OBJECT_GENERATION.fullmatch(raw):
        raise InvalidRun("The result has an invalid storage generation.")
    return int(raw)


@dataclass(frozen=True)
class PublishedResult:
    job_id: str
    run_id: str
    artifact_run_id: str
    prefix: str
    manifest_generation: int
    expires_at: datetime


class CloudResults:
    def __init__(self, handles: CloudHandles, attributes: tuple[TargetAttribute, ...]):
        self.handles = handles
        self.attributes = attributes
        self._lock = Lock()
        self._cached: OrderedDict[PublishedResult, Run] = OrderedDict()
        self._loading: dict[PublishedResult, Future[Run]] = {}

    def get(self, run_id: str, subject: str | None) -> tuple[Run, CloudReviewLog]:
        match = RESULT_ID.fullmatch(run_id)
        if not match or not subject:
            raise RunNotFound(run_id)
        job_id = match[1]
        with cloud_io():
            db = self.handles.firestore()
            ref = db.collection("jobs").document(job_id)
            row = ref.get(timeout=5, retry=None).to_dict()
            if not is_owned_result(row, subject):
                raise RunNotFound(run_id)
            attempt = row.get("attemptId")
            artifact_id = row.get("runId")
            if (
                not isinstance(attempt, str)
                or not re.fullmatch(r"[0-9a-f]{32}", attempt)
                or not isinstance(artifact_id, str)
                or not RUN_ID_PATTERN.fullmatch(artifact_id)
            ):
                raise InvalidRun("The saved result is incomplete.")
            prefix = f"jobs/{job_id}/attempts/{attempt}"
            if row.get("manifestPath") != f"{prefix}/manifest.json":
                raise InvalidRun("The result points to an invalid manifest.")
            result = PublishedResult(
                job_id,
                run_id,
                artifact_id,
                prefix,
                generation(row.get("manifestGeneration")),
                row["expiresAt"],
            )
            run = self._get_parsed(result)
            if datetime.now(UTC) >= result.expires_at:
                raise RunNotFound(run_id)
            return run, CloudReviewLog(db, ref, result, subject)

    def _get_parsed(self, result: PublishedResult) -> Run:
        with self._lock:
            if result in self._cached:
                self._cached.move_to_end(result)
                return self._cached[result]
            pending = self._loading.get(result)
            if pending is None:
                created: Future[Run] = Future()
                self._loading[result] = created
        if pending is not None:
            try:
                return pending.result(timeout=60)
            except TimeoutError as exc:
                raise CloudResultUnavailable from exc

        # Concurrent reads of this result share the download. Other jobs can load in parallel.
        try:
            run = self._load(result)
            with self._lock:
                self._cached[result] = run
                if len(self._cached) > 2:
                    self._cached.popitem(last=False)
            created.set_result(run)
            return run
        except BaseException as exc:
            created.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._loading[result]

    def _load(self, result: PublishedResult) -> Run:
        bucket = self.handles.bucket()
        manifest = _bounded_blob(
            bucket, f"{result.prefix}/manifest.json", result.manifest_generation, MAX_MANIFEST_BYTES
        )
        try:
            doc = json.loads(
                manifest.download_as_bytes(
                    if_generation_match=result.manifest_generation, retry=None, timeout=10
                )
            )
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise InvalidRun("The saved manifest is invalid.") from exc
        if not isinstance(doc, dict) or doc.get("version") != 1 or doc.get("runId") != result.artifact_run_id:
            raise InvalidRun("The saved manifest does not match the job.")
        files = doc.get("files")
        if not isinstance(files, dict) or not REQUIRED.issubset(files):
            raise InvalidRun("The saved result is missing required files.")
        remaining = MAX_RESULT_BYTES
        with TemporaryDirectory(prefix="tm-review-") as work:
            folder = Path(work) / result.run_id
            folder.mkdir()
            for name in RUN_FILES:
                if name not in files:
                    continue
                info = files[name]
                digest = info.get("sha256") if isinstance(info, dict) else None
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise InvalidRun("A result file has an invalid checksum.")
                version = generation(info.get("generation"))
                blob = _bounded_blob(bucket, f"{result.prefix}/{name}", version, remaining)
                remaining -= blob.size
                path = folder / name
                blob.download_to_filename(str(path), if_generation_match=version, timeout=30, retry=None)
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise InvalidRun("A result file did not pass its checksum.")
            return load_run(folder, self.attributes)


def _bounded_blob(bucket: storage.Bucket, path: str, version: int, max_bytes: int) -> storage.Blob:
    blob = bucket.blob(path, generation=version)
    blob.reload(if_generation_match=version, timeout=5, retry=None)
    if blob.size is None or not 0 < blob.size <= max_bytes:
        raise InvalidRun("A result file is empty or exceeds its size limit.")
    return blob


class CloudReviewLog:
    """An append-only review log for a single result that already passed the owner check."""

    def __init__(
        self, db: firestore.Client, job: firestore.DocumentReference, result: PublishedResult, subject: str
    ):
        self.db = db
        self.job = job
        self.result = result
        self.subject = subject

    def append(self, run_id: str, **decision: Unpack[ReviewFields]) -> dict[str, Any]:
        record = review_record(run_id, **decision)
        size = len((json.dumps(record, ensure_ascii=False) + "\n").encode())

        @firestore.transactional
        def write(tx: firestore.Transaction) -> int:
            doc = self.job.get(transaction=tx).to_dict()
            if not is_owned_result(doc, self.subject):
                raise RunNotFound(run_id)
            used = doc.get("reviewBytes", 0) + size
            if used > MAX_REVIEW_BYTES:
                raise ReviewLogFull(run_id)
            index = doc.get("reviewCount", 0) + 1
            ref = self.db.collection("reviews").document(submission_digest(self.result.job_id, str(index)))
            tx.create(
                ref,
                {
                    "jobId": self.result.job_id,
                    "sequence": index,
                    "expiresAt": doc["expiresAt"],
                    "record": record,
                },
            )
            tx.update(self.job, {"reviewCount": index, "reviewBytes": used})
            return index

        with cloud_io():
            return as_decision(record, write(self.db.transaction()))

    def _entries(self) -> list[dict[str, Any]]:
        if datetime.now(UTC) >= self.result.expires_at:
            raise RunNotFound(self.result.run_id)
        with cloud_io():
            query = self.db.collection("reviews").where(
                filter=firestore.FieldFilter("jobId", "==", self.result.job_id)
            )
            docs = [snap.to_dict() for snap in query.stream(timeout=10, retry=None)]
        return sorted(docs, key=lambda doc: doc["sequence"])

    def all(self, run_id: str) -> list[dict[str, Any]]:
        return [as_decision(doc["record"], doc["sequence"]) for doc in self._entries()]

    def latest(self, run_id: str) -> dict[str, dict[str, Any]]:
        return {decision["cell_id"]: decision for decision in self.all(run_id)}

    def raw(self, run_id: str) -> str:
        return "".join(json.dumps(doc["record"], ensure_ascii=False) + "\n" for doc in self._entries())
