"""System tests of the job flow: real HTTP calls to the API, a real queue and real workers.

`scripts/check.sh e2e` starts the app with two workers, a 200-row chunk size and the worker's test hooks
(a source named `slow_me` waits 15 s in each chunk) and runs these with TM_SYSTEM_API_URL set. They skip when
the server has jobs off (`/api/capabilities`), and fail when jobs are on but the queue or workers are down.

The `restart_phase` tests run in their own pytest calls, set by TM_RESTART_PHASE: check.sh restarts Redis
between phases 1 and 2 and the workers between phases 2 and 3. In an ordinary run they skip.
"""

import csv
import io
import json
import os
import time
import uuid
from pathlib import Path

import httpx
import pytest

BASE_URL = os.environ.get("TM_SYSTEM_API_URL")
PHASE = os.environ.get("TM_RESTART_PHASE", "")
FIXTURES = Path(__file__).resolve().parents[3] / "frontend" / "e2e" / "fixtures"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
FAST_JOB_S = 240  # a one-chunk job takes under a minute; the rest is queueing and a slow CI runner
THREE_CHUNK_JOB_S = 600
COLUMNS = {  # upload column -> target attribute
    "Company ID": "id",
    "Company Name": "name",
    "Country": "country",
    "Industry": "industry",
    "Assets (bn USD)": "assets",
    "Revenue (bn USD)": "revenue",
}

pytestmark = pytest.mark.skipif(
    not BASE_URL, reason="system tests: set TM_SYSTEM_API_URL (scripts/check.sh e2e)"
)


def needs_phase(phase: str) -> None:
    if PHASE != phase:
        pytest.skip(f"runs only in restart phase {phase} (TM_RESTART_PHASE)")


@pytest.fixture(scope="module")
def api():
    with httpx.Client(base_url=BASE_URL, timeout=60) as client:
        yield client


def wait_until(check, timeout_s: float, what: str, every_s: float = 1.0):
    """Call `check` until it returns something other than None; fail with `what` after the time is up."""
    end = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < end:
        try:
            last = check()
        except httpx.HTTPError:
            last = None  # the server may be restarting its queue
        if last is not None:
            return last
        time.sleep(every_s)
    pytest.fail(f"{what}: not true after {timeout_s:.0f} s")


@pytest.fixture(scope="module")
def caps(api: httpx.Client) -> dict:
    """The server's capabilities. Skips when jobs are off; fails when they are on but not available."""
    first = api.get("/api/capabilities").raise_for_status().json()
    if not first["jobs_enabled"]:
        pytest.skip("jobs are off on this server (TM_JOBS_ENABLED)")

    def available():
        now = api.get("/api/capabilities").raise_for_status().json()
        return now if now["jobs_available"] else None

    return wait_until(available, 90, "the queue and a worker are available")


def read_rows(name: str) -> tuple[list[str], list[list[str]]]:
    with (FIXTURES / name).open(newline="", encoding="utf-8") as f:
        header, *rows = list(csv.reader(f))
    return header, rows


def csv_bytes(header: list[str], rows: list[list[str]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode()


def spec_text(source: str) -> str:
    mappings = [{"source_column": column, "target_column": target} for column, target in COLUMNS.items()]
    return json.dumps(
        {"source_name": source, "mappings": mappings, "matching_method": "splink", "fusion_method": "tuned"}
    )


def post_batch(
    api: httpx.Client, raw: bytes, source: str, key: str | None = None, filename: str = "upload.csv"
) -> httpx.Response:
    return api.post(
        "/api/jobs/batch",
        files={"file": (filename, raw, "text/csv")},
        data={"spec": spec_text(source)},
        headers={"Idempotency-Key": key or uuid.uuid4().hex},
    )


def start_job(api: httpx.Client, source: str, first: int, count: int) -> dict:
    """Start a batch job on `count` rows of the 450-row upload, from row `first`."""
    header, rows = read_rows("upload_450.csv")
    response = post_batch(api, csv_bytes(header, rows[first : first + count]), source)
    assert response.status_code == 201, response.text
    return response.json()


def get_job(api: httpx.Client, job_id: str) -> dict:
    return api.get(f"/api/jobs/{job_id}").raise_for_status().json()


def wait_final(api: httpx.Client, job_id: str, timeout_s: float = FAST_JOB_S) -> dict:
    def final():
        job = get_job(api, job_id)
        return job if job["state"] in ("succeeded", "failed") else None

    return wait_until(final, timeout_s, f"job {job_id} is finished")


def succeeded(api: httpx.Client, job_id: str, timeout_s: float = FAST_JOB_S) -> dict:
    job = wait_final(api, job_id, timeout_s)
    assert job["state"] == "succeeded", job
    assert job["stage"] == "done" and job["run_id"]
    return job


def jobs_named(api: httpx.Client, source: str) -> list[dict]:
    page = api.get("/api/jobs", params={"limit": 100}).raise_for_status().json()
    return [job for job in page["items"] if job["source_name"] == source]  # newest first


def run_sources(api: httpx.Client, run_id: str) -> dict[str, int]:
    summary = api.get(f"/api/runs/{run_id}").raise_for_status().json()
    return {source["name"]: source["n_records"] for source in summary["sources"]}


def test_capabilities_describe_this_stack(caps: dict) -> None:
    assert caps["workers"] >= 2  # check.sh runs two
    assert caps["chunk_rows"] == 200  # compose.e2e.yml
    assert caps["max_upload_bytes"] == MAX_UPLOAD_BYTES
    assert caps["matching"]["splink"]["available"] and caps["fusion"]["tuned"]["available"]


def test_the_same_idempotency_key_gives_one_job(api: httpx.Client, caps: dict) -> None:
    header, rows = read_rows("upload_450.csv")
    raw = csv_bytes(header, rows[:30])
    key = uuid.uuid4().hex
    first = post_batch(api, raw, "sys_idempotent", key)
    again = post_batch(api, raw, "sys_idempotent", key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["job_id"] == first.json()["job_id"]
    assert len(jobs_named(api, "sys_idempotent")) == 1

    other = post_batch(api, raw, "sys_idempotent_other", key)  # the key with a different request
    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "idempotency_conflict"
    succeeded(api, first.json()["job_id"])


def test_a_file_over_25_mb_is_refused(api: httpx.Client, caps: dict) -> None:
    before = api.get("/api/jobs").raise_for_status().json()["total"]
    response = post_batch(api, b"x" * (MAX_UPLOAD_BYTES + 1024), "sys_too_big", filename="big.csv")
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "file_too_large"
    assert api.get("/api/jobs").raise_for_status().json()["total"] == before


def test_two_jobs_at_once_get_their_own_runs(api: httpx.Client, caps: dict) -> None:
    a = start_job(api, "sys_two_a", 0, 30)
    b = start_job(api, "sys_two_b", 30, 30)
    assert a["job_id"] != b["job_id"]
    done_a, done_b = succeeded(api, a["job_id"]), succeeded(api, b["job_id"])
    assert done_a["run_id"] != done_b["run_id"]
    sources_a, sources_b = run_sources(api, done_a["run_id"]), run_sources(api, done_b["run_id"])
    assert sources_a.get("sys_two_a") == 30 and "sys_two_b" not in sources_a
    assert sources_b.get("sys_two_b") == 30 and "sys_two_a" not in sources_b


def test_a_three_chunk_job_succeeds(api: httpx.Client, caps: dict) -> None:
    job = start_job(api, "sys_three_chunks", 0, 450)
    done = succeeded(api, job["job_id"], THREE_CHUNK_JOB_S)
    chunks = done["chunks"]
    assert (chunks["total"], chunks["succeeded"]) == (3, 3)
    assert (chunks["queued"], chunks["running"], chunks["failed"], chunks["skipped"]) == (0, 0, 0, 0)
    assert run_sources(api, done["run_id"]).get("sys_three_chunks") == 450
    runs = {run["run_id"] for run in api.get("/api/runs").raise_for_status().json()}
    assert done["run_id"] in runs
    # check.sh then looks for this job's matching/merge.json, which only a job of several chunks writes.


def test_restart_phase1_a_job_finishes(api: httpx.Client, caps: dict) -> None:
    needs_phase("1")
    job = start_job(api, "restart_check", 0, 30)
    assert succeeded(api, job["job_id"])["run_id"]


def test_restart_phase2_the_record_survives_a_redis_restart(api: httpx.Client, caps: dict) -> None:
    needs_phase("2")
    matching = jobs_named(api, "restart_check")
    assert len(matching) == 1, "the job from phase 1 is gone from the list"
    old = matching[0]
    assert old["state"] == "succeeded" and old["run_id"].endswith(old["job_id"][:8])
    assert get_job(api, old["job_id"]) == old
    runs = {run["run_id"] for run in api.get("/api/runs").raise_for_status().json()}
    assert old["run_id"] in runs

    after = start_job(api, "restart_after", 0, 30)  # the workers found Redis again
    assert succeeded(api, after["job_id"])["job_id"] != old["job_id"]


def test_restart_phase2_a_slow_job_is_running(api: httpx.Client, caps: dict) -> None:
    needs_phase("2")
    job = start_job(api, "slow_me", 0, 30)

    def in_its_chunk():
        now = get_job(api, job["job_id"])
        return now if now["state"] == "running" and now["chunks"]["running"] == 1 else None

    wait_until(in_its_chunk, 120, "the slow job's chunk is running", every_s=0.5)


def test_restart_phase3_a_lost_job_fails_and_retry_succeeds(api: httpx.Client, caps: dict) -> None:
    needs_phase("3")
    lost = jobs_named(api, "slow_me")[0]
    assert lost["state"] in ("running", "failed"), "the slow job should not have finished"
    # The nine-second test lease expires, then two scans run three seconds apart.
    failed = wait_final(api, lost["job_id"], 45)
    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "worker_lost"

    retry = api.post(f"/api/jobs/{lost['job_id']}/retry", headers={"Idempotency-Key": uuid.uuid4().hex})
    assert retry.status_code == 201, retry.text
    assert retry.json()["retry_of"] == lost["job_id"]
    assert succeeded(api, retry.json()["job_id"])["run_id"]
