"""Shared fixtures: a tiny hand-written run whose expected numbers are worked out in comments."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Worker
from rq.serializers import JSONSerializer

from trustmerge_api.config import PACKAGE_DIR, Settings
from trustmerge_api.jobs.models import ErrorResponse
from trustmerge_api.main import create_app

SCHEMA = PACKAGE_DIR / "resources" / "companies_target_schema.json"

FUSED = """_id,name,founded,country,city,industry,assets,revenue,keypeople
c1,Acme,1921-01-01,United States,Boston,Software,1000000000,500000000,
c2,Globex,,Germany,,Banks,,,
"""

# Confidence = (agreeing sources + 1) / (sources with a value + 2); None when no source has a value
# and nothing was fused.
#   c1 name      Acme vs Acme, ACME (same words)          2/2 -> 0.75   auto_accepted at 0.75
#   c1 founded   1921 vs 1921-05-01 (same year), 1925      1/2 -> 0.5    needs_review
#   c1 country   3 x United States                         3/3 -> 0.8    auto_accepted
#   c1 city      Boston, one source                        1/1 -> 0.667  needs_review
#   c1 industry  no candidates, fused Software             0/0 -> 0.5    needs_review
#   c1 assets    1.000e9 vs 1.000e9, 1.015e9 (1.5% < 2%)   2/2 -> 0.75   auto_accepted
#   c1 revenue   5e8 vs 5e8, 6e8                           1/2 -> 0.5    needs_review
#   c1 keypeople nothing                                   None          unresolved
#   c2 name      Globex, one source                        1/1 -> 0.667  needs_review
#   c2 founded   fused empty, one source has 1950          0.0           needs_review
#   c2 country   Germany vs Germany, Deutschland           1/2 -> 0.5    needs_review
#   c2 industry  no candidates, fused Banks                0/0 -> 0.5    needs_review
#   c2 city, assets, revenue, keypeople: nothing           None          unresolved
# Totals at 0.75: 16 cells, 3 auto_accepted, 8 needs_review, 5 unresolved.
CANDIDATES = """cluster_id,attribute,record_id,source,value
c1,name,r1,forbes,Acme
c1,name,r2,dbpedia,ACME
c1,founded,r2,dbpedia,1921-05-01
c1,founded,r3,fullcontact,1925-01-01
c1,country,r1,forbes,United States
c1,country,r2,dbpedia,United States
c1,country,r3,fullcontact,United States
c1,city,r2,dbpedia,Boston
c1,assets,r1,forbes,1000000000
c1,assets,r2,dbpedia,1015000000
c1,revenue,r1,forbes,500000000
c1,revenue,r2,dbpedia,600000000
c2,name,r4,forbes,Globex
c2,founded,r5,dbpedia,1950-01-01
c2,country,r4,forbes,Germany
c2,country,r5,dbpedia,Deutschland
"""


# A run whose candidates.csv has the fusion-side columns (`score`, `fusion_value`). Fusion keeps an ambiguous
# ("weak") industry label in `value`, so that it does not count as agreement, and the GICS name it compared in
# `fusion_value`. Support and agreement use `value`; the model score, options and provenance use that.
#   m1 industry  dbpedia "Telecommunication" maps to Diversified Telecommunication Services, score 0.1132
#                support 0 of 1 (a weak label is no agreement); confidence 0.1132, the model's score for it
#   m2 industry  forbes "Banks" (own name), dbpedia "Finance" (maps to Diversified Financials); fused Banks
#                support 1 of 2, confidence 0.9; options: Banks [forbes], Diversified Financials [dbpedia]
#   m3 industry  dbpedia "Software" with an empty fusion_value (not mapped); fused Software, confidence 0.8
#   m4 industry  dbpedia "Telecommunication" and forbes "Telecom" both map to Diversified Telecommunication
#                Services; support 0 of 2, confidence = the highest score among them, 0.4
MAPPED_FUSED = """_id,name,founded,country,city,industry,assets,revenue,keypeople
m1,A-Mobile,,,,Diversified Telecommunication Services,,,
m2,Bankco,,,,Banks,,,
m3,Plainco,,,,Software,,,
m4,Telco,,,,Diversified Telecommunication Services,,,
"""

MAPPED_CANDIDATES = """cluster_id,attribute,record_id,source,value,score,fusion_value
m1,industry,r1,dbpedia,Telecommunication,0.1132,Diversified Telecommunication Services
m2,industry,r2,forbes,Banks,0.9,Banks
m2,industry,r3,dbpedia,Finance,0.3,Diversified Financials
m3,industry,r4,dbpedia,Software,0.8,
m4,industry,r5,dbpedia,Telecommunication,0.4,Diversified Telecommunication Services
m4,industry,r6,forbes,Telecom,0.2,Diversified Telecommunication Services
"""


# The same columns without `score`: the API scores a run like this by source agreement, as it did before the
# column existed, so a weak label still does not count.
#   w1 industry  dbpedia "Health care" (weak), forbes "Health Care Providers & Services"; 1 of 2 -> 0.5
#                (counting the weak label would give 2 of 2 -> 0.75 and auto-accept it at 0.75)
#   w2 industry  dbpedia "Health care" (weak) only; 0 of 1 -> 0.3333
WEAK_FUSED = """_id,name,industry
w1,Clinic Co,Health Care Providers & Services
w2,Dental Co,Health Care Providers & Services
"""

WEAK_CANDIDATES = """cluster_id,attribute,record_id,source,value,fusion_value
w1,industry,r1,dbpedia,Health care,Health Care Providers & Services
w1,industry,r2,forbes,Health Care Providers & Services,Health Care Providers & Services
w2,industry,r3,dbpedia,Health care,Health Care Providers & Services
"""


def write_run(
    base: Path,
    run_id: str = "tiny",
    fused: str = FUSED,
    candidates: str | None = CANDIDATES,
    extra: dict[str, str] | None = None,
) -> Path:
    run = base / run_id
    run.mkdir(parents=True, exist_ok=True)
    (run / "fused.csv").write_text(fused)
    if candidates is not None:
        (run / "candidates.csv").write_text(candidates)
    for name, content in (extra or {}).items():
        (run / name).write_text(content)
    return run


@pytest.fixture
def runs_dir(tmp_path: Path) -> Path:
    base = tmp_path / "runs"
    write_run(
        base,
        extra={
            "run.json": '{"method": "Tiny test run", "description": "two entities"}',
            "scores.json": '{"validation": {"overall_accuracy_all_gold": 0.5}}',
        },
    )
    return base


@pytest.fixture
def settings(tmp_path: Path, runs_dir: Path) -> Settings:
    return Settings(
        runs_dir=runs_dir,
        reviews_dir=tmp_path / "reviews",
        sample_runs_dir=None,
        schema_path=SCHEMA,
        default_threshold=0.75,
        cors_origins=("http://localhost:5173",),
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def cell_id(client: TestClient, run_id: str, entity: str, attribute: str) -> str:
    page = client.get(
        f"/api/runs/{run_id}/cells", params={"status": "all", "q": entity, "attribute": attribute}
    ).json()
    assert page["total"] == 1, page
    return page["items"][0]["cell_id"]


@pytest.fixture
def mapped_run(runs_dir: Path) -> str:
    """Writes the `mapped` run (see MAPPED_CANDIDATES) next to `tiny` and returns its id."""
    write_run(runs_dir, run_id="mapped", fused=MAPPED_FUSED, candidates=MAPPED_CANDIDATES)
    return "mapped"


@pytest.fixture
def weak_run(runs_dir: Path) -> str:
    """Writes the `weak` run (see WEAK_CANDIDATES), scored by agreement, and returns its id."""
    write_run(runs_dir, run_id="weak", fused=WEAK_FUSED, candidates=WEAK_CANDIDATES)
    return "weak"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RedisServer:
    """A real redis-server of this test run: a free port, its own folder, optionally an append-only file."""

    def __init__(self, directory: Path, *, appendonly: bool = False, port: int | None = None):
        self.directory = directory
        self.appendonly = appendonly
        self.port = port or free_port()
        self.proc: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        return f"redis://127.0.0.1:{self.port}/0"

    def client(self) -> Redis:
        return Redis.from_url(self.url)

    def start(self) -> RedisServer:
        binary = shutil.which("redis-server")
        if binary is None:
            pytest.fail("redis-server is not installed: run these tests in the API dev container")
        self.directory.mkdir(parents=True, exist_ok=True)
        args = [binary, "--port", str(self.port), "--bind", "127.0.0.1", "--dir", str(self.directory)]
        args += [
            "--save",
            "",
            "--appendonly",
            "yes" if self.appendonly else "no",
            "--appendfsync",
            "everysec",
        ]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                if self.client().ping():
                    return self
            except (OSError, RedisError):
                time.sleep(0.1)
        pytest.fail("redis-server did not start")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)


@pytest.fixture(scope="session")
def redis_server(tmp_path_factory) -> Iterator[RedisServer]:
    server = RedisServer(tmp_path_factory.mktemp("redis")).start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def persistent_redis(tmp_path) -> Iterator[RedisServer]:
    """A Redis with an append-only file, which a test can shut down and start again."""
    server = RedisServer(tmp_path / "redis-aof", appendonly=True).start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def redis(redis_server: RedisServer) -> Iterator[Redis]:
    conn = redis_server.client()
    conn.flushall()
    yield conn
    conn.flushall()
    conn.close()


@pytest.fixture
def redis_url(redis_server: RedisServer) -> str:
    return redis_server.url


# What a worker with every method available reports at start (the plan's `tm:capabilities`).
WORKER_REPORT = {
    "jev": {"available": True, "reason": None},
    "jev_matching": {"available": True, "reason": None},
    "calibrated": {"available": True, "reason": None},
    "chunk_rows": 2000,
    "worker_version": "0.1.0",
    "written_at": "2026-11-30T14:00:00Z",
}


def start_fake_worker(redis: Redis, report: dict | None = None, name: str = "test-worker") -> Worker:
    """Register an RQ worker and its capability report, as a running `tm-worker` would."""
    redis.set("tm:capabilities", json.dumps(WORKER_REPORT if report is None else report))
    worker = Worker(["tm-high"], connection=redis, name=name)
    worker.register_birth()
    return worker


@pytest.fixture
def worker_up(redis: Redis) -> Iterator[Worker]:
    worker = start_fake_worker(redis)
    yield worker
    worker.register_death()


@pytest.fixture
def jobs_settings(settings: Settings, redis_url: str, tmp_path: Path) -> Settings:
    """Settings with jobs on, a real Redis, and a jobs folder and an app-runs folder of their own."""
    return replace(
        settings,
        jobs_enabled=True,
        redis_url=redis_url,
        jobs_dir=tmp_path / "jobs",
        app_runs_dir=tmp_path / "app_runs",
    )


@pytest.fixture
def jobs_client(jobs_settings: Settings, redis: Redis, worker_up: Worker) -> TestClient:
    """The API with jobs on, an empty Redis and a live worker; a server error is an answer, not a raise."""
    return TestClient(create_app(jobs_settings), raise_server_exceptions=False)


MAPPINGS = [
    {"source_column": "Company ID", "target_column": "id"},
    {"source_column": "Company Name", "target_column": "name"},
    {"source_column": "Country", "target_column": "country"},
]


def make_csv(rows: int = 3, header: tuple[str, ...] = ("Company ID", "Company Name", "Country")) -> bytes:
    lines = [",".join(header)]
    lines += [",".join([f"id{i}", f"Company {i}", "Canada"][: len(header)]) for i in range(1, rows + 1)]
    return ("\n".join(lines) + "\n").encode()


def make_spec(**changes) -> str:
    return json.dumps({"source_name": "acme_list", "mappings": MAPPINGS, **changes})


def post_batch(
    client: TestClient,
    *,
    key: str | None = "key-0123456789",
    data: bytes | None = None,
    spec: str | None = None,
    filename: str = "acme.csv",
):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post(
        "/api/jobs/batch",
        files={"file": (filename, make_csv() if data is None else data, "text/csv")},
        data={"spec": make_spec() if spec is None else spec},
        headers=headers,
    )


def post_single(client: TestClient, body: dict | None = None, key: str | None = "key-single-0123"):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/api/jobs/single", json=body or {"entry": {"name": "Acme Corp"}}, headers=headers)


SHARED = Path(__file__).resolve().parents[3] / "docs" / "shared_formats"


def code_of(reply) -> tuple[int, str]:
    """The status and `detail.code` of an error answer, which must be an ErrorResponse."""
    return reply.status_code, ErrorResponse.model_validate(reply.json()).detail.code


def hash_of(redis: Redis, job_id: str) -> dict[str, str]:
    return {k.decode(): v.decode() for k, v in redis.hgetall(f"tm:job:{job_id}").items()}


def queued(redis: Redis, queue: str = "tm-high") -> list[str]:
    return list(Queue(queue, connection=redis, serializer=JSONSerializer).job_ids)
