"""Test helpers: a job world (folders, settings, fake stage tools) and a way to run jobs through RQ."""

from __future__ import annotations

import csv
import json
import secrets
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from redis import Redis
from rq import Queue, SimpleWorker
from rq.job import Job
from rq.serializers import JSONSerializer

FAKE = Path(__file__).parent / "fake_stages" / "fake_stage.py"
UPLOAD_COLUMNS = ["Company ID", "Company Name", "Country"]
MAPPINGS = [
    {"source_column": "Company ID", "target_column": "id"},
    {"source_column": "Company Name", "target_column": "name"},
    {"source_column": "Country", "target_column": "country"},
]
BENCH_MAPPING = """source_dataset,source_column,target_dataset,target_column,score,notes
forbes,forbes_url,target_schema,id,0.95,llm_based_matching
forbes,company,target_schema,name,0.95,llm_based_matching
dbpedia,entity_uri,target_schema,id,0.95,llm_based_matching
dbpedia,org_name,target_schema,name,0.95,llm_based_matching
fullcontact,Attribute_1,target_schema,id,0.95,llm_based_matching
fullcontact,Attribute_2,target_schema,name,0.95,llm_based_matching
"""
BENCH_COLUMNS = {
    "forbes": ("forbes_url", "company"),
    "dbpedia": ("entity_uri", "org_name"),
    "fullcontact": ("Attribute_1", "Attribute_2"),
}


def write_rows(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


@dataclass
class World:
    """Folders, Redis and fake stage tools for one test. `env` is what the worker's settings are read from."""

    root: Path
    redis_url: str
    redis: Redis
    env: dict[str, str] = field(default_factory=dict)

    @property
    def jobs(self) -> Path:
        return self.root / "jobs"

    @property
    def app_runs(self) -> Path:
        return self.root / "app_runs"

    @property
    def models(self) -> Path:
        return self.root / "models"

    @property
    def control(self) -> Path:
        return self.root / "control"

    def set_control(self, **control: object) -> None:
        (self.control / "control.json").write_text(json.dumps(control))

    def calls(self, kind: str | None = None) -> list[dict]:
        path = self.control / "calls.jsonl"
        if not path.exists():
            return []
        found = [json.loads(line) for line in path.read_text().splitlines()]
        return [c for c in found if kind is None or c["kind"] == kind]

    def record(self, job_id: str) -> dict[str, str]:
        return {k.decode(): v.decode() for k, v in self.redis.hgetall(f"tm:job:{job_id}").items()}

    def chunks(self, job_id: str) -> dict[int, dict]:
        raw = self.redis.hgetall(f"tm:job:{job_id}:chunks")
        return {int(k): json.loads(v) for k, v in raw.items()}

    def queue(self, name: str) -> Queue:
        return Queue(name, connection=self.redis, serializer=JSONSerializer)

    def reduces(self, job_id: str) -> list[str]:
        """The reduce jobs waiting in the high queue."""
        return [i for i in self.queue("tm-high").job_ids if i == f"{job_id}-reduce"]

    def rq_job(self, rq_id: str) -> Job:
        return Job.fetch(rq_id, connection=self.redis, serializer=JSONSerializer)

    def work(self) -> None:
        """Run every queued RQ job, in this process, until the queues are empty."""
        SimpleWorker(["tm-high", "tm-default"], connection=self.redis, serializer=JSONSerializer).work(
            burst=True
        )

    def make_job(
        self,
        rows: int = 5,
        source: str = "acme_list",
        matching: str = "splink",
        fusion: str = "tuned",
        retry_of: str | None = None,
        age_s: int = 0,
        enqueue: bool = True,
    ) -> str:
        """The folder and the Redis record the API would make for an upload."""
        job_id = secrets.token_hex(8)
        created = datetime.now(UTC).timestamp() - age_s
        created_at = datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        job = self.jobs / job_id
        write_rows(
            job / "input" / "upload.csv",
            [*UPLOAD_COLUMNS, "Extra"],
            [[f"R{i:05d}", f"Company {i}", "Canada", "dropped"] for i in range(rows)],
        )
        spec = {
            "job_id": job_id,
            "input_kind": "batch",
            "source_name": source,
            "mappings": MAPPINGS,
            "matching_method": matching,
            "fusion_method": fusion,
            "filename": "upload.csv",
            "n_rows": rows,
            "n_columns": 4,
            "created_at": created_at,
            "retry_of": retry_of,
        }
        (job / "spec.json").write_text(json.dumps(spec))
        record = {
            "job_id": job_id,
            "schema_version": "1",
            "input_kind": "batch",
            "source_name": source,
            "filename": "upload.csv",
            "n_rows": str(rows),
            "matching_method": matching,
            "fusion_method": fusion,
            "state": "queued",
            "stage": "queued",
            "created_at": created_at,
        }
        if retry_of:
            record["retry_of"] = retry_of
        self.redis.hset(f"tm:job:{job_id}", mapping=record)
        self.redis.zadd("tm:jobs", {job_id: created})
        if enqueue:
            self.queue("tm-high").enqueue(
                "tm_worker.tasks.prepare",
                args=[job_id],
                job_id=f"{job_id}-prepare",
                job_timeout=1200,
                result_ttl=86400,
                failure_ttl=604800,
            )
        return job_id


def build_world(root: Path, redis_url: str, redis: Redis) -> World:
    """Folders, a small benchmark and the settings that point the worker at the fake stage tools."""
    world = World(root, redis_url, redis)
    data = root / "bench-data"
    for name, (id_col, name_col) in BENCH_COLUMNS.items():
        write_rows(
            data / f"{name}.csv",
            [id_col, name_col],
            [[f"{name}:{i}", f"{name.title()} Co {i}"] for i in range(4)],
        )
        (data / f"{name}_metadata.json").write_text("{}")
    (root / "bench-mapping.csv").write_text(BENCH_MAPPING)
    world.control.mkdir()

    def tool(kind: str) -> str:
        return f"{sys.executable} {FAKE} {kind} {world.control}"

    world.env = {
        "TM_REDIS_URL": redis_url,
        "TM_JOBS_DIR": str(world.jobs),
        "TM_APP_RUNS_DIR": str(world.app_runs),
        "TM_RUNS_DIR": str(root / "runs"),
        "TM_MODEL_STORE": str(world.models),
        "TM_BENCH": str(root / "bench"),
        "TM_BASELINE_DATA_DIR": str(data),
        "TM_BASELINE_MAPPING": str(root / "bench-mapping.csv"),
        "TM_FROZEN_TUNED_RUN": str(root / "frozen"),
        "TM_CALIBRATED_MODEL_DIR": str(root / "logreg"),
        "TM_JEV_CACHE_DIR": str(root / "jev-cache"),
        "TM_CHUNK_ROWS": "200",
        "TM_INGESTION_CMD": tool("ingestion"),
        "TM_MATCHING_CMD": tool("matching"),
        "TM_JEV_MATCH_CMD": tool("jev-match"),
        "TM_FUSION_CMD": tool("fusion"),
    }
    return world


def mark_running(world: World, job_id: str, chunks: int | None = None, stage: str = "matching") -> None:
    """Put a job in the state `prepare` leaves it in: running, and with `chunks` queued chunk entries."""
    world.redis.hset(
        f"tm:job:{job_id}", mapping={"state": "running", "stage": stage, "started_at": "2026-11-30T14:05:11Z"}
    )
    if chunks is not None:
        world.redis.hset(f"tm:job:{job_id}", "chunks_total", str(chunks))
        for k in range(chunks):
            entry = {"state": "queued", "rows": 10, "worker": None, "started_at": None, "finished_at": None}
            world.redis.hset(f"tm:job:{job_id}:chunks", str(k), json.dumps(entry | {"error_code": None}))


def pid_is_gone(pid: int) -> bool:
    """True if the process does not exist or is only a zombie (nobody has collected it yet)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return True
    return state == "Z"
