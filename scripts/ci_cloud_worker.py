"""Run the Cloud Run worker command against local Firestore and Storage."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore, storage


def smoke() -> None:
    project = "demo-trustmerge"
    database = "worker-runtime"
    db = firestore.Client(
        project=project, database=database, credentials=AnonymousCredentials()
    )
    store = storage.Client(project=project, credentials=AnonymousCredentials())
    job = uuid4().hex[:16]
    bucket = store.create_bucket(f"runtime-{job}", timeout=15)
    now = datetime.now(UTC)
    ends = now + timedelta(days=1)
    record = db.collection("jobs").document(job)
    record.set(
        {
            "jobId": job,
            "state": "queued",
            "sourceName": "example",
            "inputsReady": True,
            "createdAt": now,
            "rootCreatedAt": now,
            "expiresAt": ends,
        },
        timeout=15,
    )
    data = {
        "job_id": job,
        "source_name": "example",
        "input_kind": "single",
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "matching_method": "splink",
        "fusion_method": "tuned",
        "mappings": [
            {"source_column": key, "target_column": key} for key in ("id", "name")
        ],
    }
    bucket.blob(f"jobs/{job}/input/spec.json").upload_from_string(
        json.dumps(data), timeout=15
    )
    bucket.blob(f"jobs/{job}/input/upload.csv").upload_from_string(
        "id,name\n1,Example Company\n", timeout=15
    )
    env = {
        **os.environ,
        "TM_CLOUD_JOB_ID": job,
        "TM_CLOUD_BUCKET": bucket.name,
        "TM_CLOUD_PROJECT": project,
        "TM_CLOUD_DATABASE": database,
        "TM_DEMO_ENDS_AT": ends.isoformat(),
    }
    subprocess.run(["tm-worker", "run-cloud"], env=env, check=True, timeout=150)
    done = record.get(timeout=15).to_dict()
    assert (done["state"], done["stage"]) == ("succeeded", "done"), done
    manifest = bucket.blob(
        done["manifestPath"], generation=int(done["manifestGeneration"])
    )
    files = json.loads(manifest.download_as_bytes(timeout=15))["files"]
    assert {"run.json", "fused.csv", "candidates.csv"} <= files.keys()


if __name__ == "__main__":
    smoke()
