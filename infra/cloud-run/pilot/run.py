"""Run one fixed synthetic upload through the MS4 pipeline and verify its export."""

import argparse
import csv
import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from typing import NamedTuple

COMPANY = "TrustMerge Demo Lantern Company"
BUCKET = "trustmerge-ms4-demo-587577989771"


def export_run(run: Path, archive: Path) -> int:
    with (run / "fused.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    if sum(row["name"] == COMPANY for row in rows) != 1:
        raise ValueError("Expected the one synthetic company in fused.csv")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as out:
        for name in ("fused.csv", "candidates.csv", "membership.csv", "run.json"):
            out.write(run / name, arcname=name)
    return len(rows)


class Destination(NamedTuple):
    job_id: str
    created_at: str


def destination(job_id: str, created_at: str) -> Destination:
    if not re.fullmatch(r"[0-9a-f]{16}", job_id):
        raise ValueError("Expected a 16-character job ID")
    timestamp = datetime.fromisoformat(created_at)
    if timestamp.utcoffset() != UTC.utcoffset(None):
        raise ValueError("Expected a UTC creation time")
    return Destination(job_id, timestamp.isoformat().replace("+00:00", "Z"))


def publish(archive: Path, target: Destination) -> str:
    endpoint = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
    with urlopen(Request(endpoint, headers={"Metadata-Flavor": "Google"}), timeout=10) as resp:
        token = json.load(resp)["access_token"]
    name = f"jobs/{target.job_id}/attempts/pilot/export.zip"
    metadata = json.dumps({"name": name, "customTime": target.created_at}).encode()
    boundary = uuid.uuid4().hex.encode()
    body = b"".join([
        b"--", boundary, b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n",
        metadata, b"\r\n--", boundary, b"\r\nContent-Type: application/zip\r\n\r\n",
        archive.read_bytes(), b"\r\n--", boundary, b"--\r\n",
    ])
    query = urlencode({"uploadType": "multipart", "ifGenerationMatch": 0, "fields": "generation"})
    request = Request(f"https://storage.googleapis.com/upload/storage/v1/b/{BUCKET}/o?{query}",
                      data=body, headers={"Authorization": "Bearer " + token,
                      "Content-Type": "multipart/related; boundary=" + boundary.decode()})
    with urlopen(request, timeout=60) as resp:
        return json.load(resp)["generation"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-export", type=Path, help="Write the archive locally for a preflight")
    args = parser.parse_args()
    target = None
    if args.local_export is None:
        target = destination(os.environ["PILOT_JOB_ID"], os.environ["PILOT_CREATED_AT"])

    from tm_worker.settings import load_settings
    from tm_worker.smoke import smoke

    with tempfile.TemporaryDirectory(prefix="tm-pilot-") as scratch:
        work = Path(scratch)
        run = smoke(load_settings(), Path("/fixtures"), work)
        archive = args.local_export or work / "export.zip"
        count = export_run(run, archive)
        result = {"rows": count, "synthetic_companies": 1, "run": run.name,
                  "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
        if target is not None:
            result["generation"] = publish(archive, target)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
