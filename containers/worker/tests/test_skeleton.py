"""The skeleton: capabilities, the RQ worker and its three stub jobs, and `tm-worker smoke` on fake stages."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import textwrap
import zlib
from pathlib import Path

import jsonschema
import pytest
from redis import Redis
from rq import Queue, Worker
from rq.serializers import JSONSerializer

from conftest import free_port
from tm_worker import main as worker_main
from tm_worker import smoke, tasks
from tm_worker.settings import load_settings

SHARED = Path(__file__).resolve().parents[3] / "docs" / "shared_formats"
JOB_ID = "3f9a1c7e5b2d4a60"
RECORD = json.loads((SHARED / "examples" / "job_record.json").read_text())
RECORD_SCHEMA = json.loads((SHARED / "job_record.schema.json").read_text())


def create_job(redis: Redis, **changes: str) -> str:
    """The job hash the API would write: a queued job."""
    record = {**RECORD, "job_id": JOB_ID, "state": "queued", "stage": "queued", **changes}
    for name in ("started_at", "chunks_total"):
        record.pop(name, None)
    redis.hset(f"tm:job:{JOB_ID}", mapping=record)
    return f"tm:job:{JOB_ID}"


def job_hash(redis: Redis) -> dict[str, str]:
    return {k.decode(): v.decode() for k, v in redis.hgetall(f"tm:job:{JOB_ID}").items()}


@pytest.fixture
def worker_env(redis_url, monkeypatch):
    """The environment of a worker on the test Redis. The RQ work horse is forked, so it inherits it."""
    monkeypatch.setenv("TM_REDIS_URL", redis_url)
    return {"TM_REDIS_URL": redis_url, "TM_CHUNK_ROWS": "500", "TM_CALIBRATED_MODEL_DIR": "/nowhere"}


class TestCapabilities:
    def test_jev_fusion_needs_the_flag_and_a_key(self):
        on = load_settings({"TM_JEV_ENABLED": "true"})
        key = {"OPENROUTER_API_KEY": "fake-key"}
        assert worker_main.capabilities(on, key, jev_probe=lambda cmd, env: True)["jev"] == {
            "available": True,
            "reason": None,
        }
        no_key = worker_main.capabilities(on, {"OPENROUTER_API_KEY": "  "}, jev_probe=lambda cmd, env: True)
        assert no_key["jev"] == {"available": False, "reason": "No Jev key is set on the worker."}
        off = worker_main.capabilities(load_settings({}), key, jev_probe=lambda cmd, env: True)
        assert off["jev"] == {"available": False, "reason": "Jev is turned off on the worker."}

    def test_jev_matching_also_needs_a_matcher_command_that_answers(self):
        on = load_settings({"TM_JEV_ENABLED": "true"})
        key = {"OPENROUTER_API_KEY": "fake-key"}
        works = worker_main.capabilities(on, key, jev_probe=lambda cmd, env: True)
        assert works["jev_matching"] == {"available": True, "reason": None}
        missing = worker_main.capabilities(on, key, jev_probe=lambda cmd, env: False)
        assert missing["jev_matching"] == {
            "available": False,
            "reason": "The Jev matcher is not installed on the worker.",
        }
        # A missing matcher turns off Jev matching only, not Jev fusion.
        assert missing["jev"] == {"available": True, "reason": None}

    def test_jev_matching_is_off_wherever_jev_is_off(self):
        key = {"OPENROUTER_API_KEY": "fake-key"}
        off = worker_main.capabilities(load_settings({}), key, jev_probe=lambda cmd, env: True)
        assert (
            off["jev_matching"]
            == off["jev"]
            == {"available": False, "reason": "Jev is turned off on the worker."}
        )
        no_key = worker_main.capabilities(
            load_settings({"TM_JEV_ENABLED": "true"}), {}, jev_probe=lambda cmd, env: True
        )
        assert no_key["jev_matching"] == no_key["jev"]
        assert no_key["jev_matching"]["reason"] == "No Jev key is set on the worker."

    def test_the_matcher_command_is_not_tried_while_jev_is_off_or_has_no_key(self):
        def probe(cmd, env):
            raise AssertionError("the command must not run")

        worker_main.capabilities(load_settings({}), {"OPENROUTER_API_KEY": "fake-key"}, jev_probe=probe)
        worker_main.capabilities(load_settings({"TM_JEV_ENABLED": "true"}), {}, jev_probe=probe)

    def test_the_matcher_is_probed_with_its_own_command_and_the_given_env(self):
        seen = []
        settings = load_settings({"TM_JEV_ENABLED": "true", "TM_JEV_MATCH_CMD": "/x/python /x/jev_match.py"})
        env = {"OPENROUTER_API_KEY": "fake-key"}
        worker_main.capabilities(settings, env, jev_probe=lambda cmd, e: seen.append((cmd, e)) or True)
        assert seen == [(("/x/python", "/x/jev_match.py"), env)]

    def test_the_probe_asks_the_command_for_help_with_no_credentials(self, tmp_path):
        seen = tmp_path / "seen.json"
        script = tmp_path / "jev.py"
        script.write_text(
            "import json, os, sys\n"
            "seen = {'argv': sys.argv[1:], 'env': sorted(os.environ)}\n"
            f"open({str(seen)!r}, 'w').write(json.dumps(seen))\n"
        )
        env = {"PATH": "/usr/bin", "HOME": "/tmp", "OPENROUTER_API_KEY": "fake-key-123"}
        assert worker_main.command_answers_help([sys.executable, str(script)], env) is True
        called = json.loads(seen.read_text())
        assert called["argv"] == ["--help"]
        assert "OPENROUTER_API_KEY" not in called["env"]
        assert "HOME" in called["env"]

    @pytest.mark.parametrize(
        "cmd",
        [
            [sys.executable, "-c", "import sys; sys.exit(2)"],
            ["/no/such/jev"],
            [sys.executable, "-c", "import time; time.sleep(30)"],
        ],
        ids=["exits-nonzero", "missing", "hangs"],
    )
    def test_the_probe_is_false_when_the_command_fails_is_missing_or_hangs(self, cmd):
        assert worker_main.command_answers_help(cmd, {}, timeout_s=1) is False

    def test_the_key_itself_is_never_in_the_report(self):
        report = worker_main.capabilities(
            load_settings({"TM_JEV_ENABLED": "true"}),
            {"OPENROUTER_API_KEY": "fake-key-123"},
            jev_probe=lambda cmd, env: True,
        )
        assert "fake-key-123" not in json.dumps(report)

    def test_calibrated_needs_its_model_folder(self, tmp_path):
        present = load_settings({"TM_CALIBRATED_MODEL_DIR": str(tmp_path)})
        assert worker_main.capabilities(present, {})["calibrated"] == {"available": True, "reason": None}
        absent = load_settings({"TM_CALIBRATED_MODEL_DIR": str(tmp_path / "missing")})
        assert worker_main.capabilities(absent, {})["calibrated"]["available"] is False

    def test_it_reports_the_chunk_size_and_a_utc_time(self):
        report = worker_main.capabilities(load_settings({"TM_CHUNK_ROWS": "700"}), {})
        assert report["chunk_rows"] == 700
        assert report["worker_version"]
        assert report["written_at"].endswith("Z")


class TestWaitForRedis:
    def test_returns_when_redis_answers(self, redis):
        worker_main.wait_for_redis(redis, tries=1)

    def test_gives_up_after_the_tries(self):
        sleeps: list[float] = []
        dead = Redis.from_url(f"redis://127.0.0.1:{free_port()}/0", socket_connect_timeout=1)
        with pytest.raises(SystemExit, match="3 tries"):
            worker_main.wait_for_redis(dead, tries=3, delay_s=0.5, sleep=sleeps.append)
        assert sleeps == [0.5, 0.5]


class TestStubJobs:
    @pytest.mark.parametrize(
        ("run", "stage"),
        [
            (lambda: tasks.prepare(JOB_ID), "preparing"),
            (lambda: tasks.match_chunk(JOB_ID, 0), "matching"),
            (lambda: tasks.reduce(JOB_ID), "merging"),
        ],
        ids=["prepare", "match_chunk", "reduce"],
    )
    def test_each_step_fails_its_job_with_not_implemented(self, redis, worker_env, run, stage):
        create_job(redis)
        run()
        record = job_hash(redis)
        assert (record["state"], record["stage"], record["error_code"]) == (
            "failed",
            stage,
            "not_implemented",
        )
        assert record["error_message"] == tasks.NOT_IMPLEMENTED_MESSAGE
        assert record["finished_at"].endswith("Z")

    def test_the_failure_is_written_in_one_redis_call(self, redis, worker_env):
        class OnlyEval:
            """Any other command, such as HSETNX then HSET, raises: a reader could see half a failure."""

            def eval(self, *args):
                return redis.eval(*args)

        create_job(redis)
        assert tasks.fail_not_implemented(JOB_ID, "prepare", OnlyEval()) is True
        assert job_hash(redis)["state"] == "failed"
        assert tasks.fail_not_implemented(JOB_ID, "prepare", OnlyEval()) is False

    def test_what_it_writes_matches_the_job_record_schema(self, redis, worker_env):
        create_job(redis)
        tasks.prepare(JOB_ID)
        jsonschema.validate(job_hash(redis), RECORD_SCHEMA)

    def test_the_first_failure_wins(self, redis, worker_env):
        create_job(redis, error_code="matching_failed", state="failed", stage="matching")
        before = job_hash(redis)
        tasks.reduce(JOB_ID)
        assert job_hash(redis) == before

    def test_a_job_with_no_record_is_left_alone(self, redis, worker_env):
        tasks.prepare(JOB_ID)
        assert redis.exists(f"tm:job:{JOB_ID}") == 0

    def test_a_second_delivery_changes_nothing(self, redis, worker_env):
        create_job(redis)
        tasks.prepare(JOB_ID)
        first = job_hash(redis)
        tasks.prepare(JOB_ID)
        assert job_hash(redis) == first


class TestWorker:
    def test_the_worker_listens_to_high_then_default_and_runs_a_json_queued_job(
        self, redis, worker_env, monkeypatch
    ):
        create_job(redis)
        queue = Queue("tm-high", connection=redis, serializer=JSONSerializer)
        queue.enqueue("tm_worker.tasks.prepare", JOB_ID, job_id=f"{JOB_ID}-prepare")
        raw = redis.hget(f"rq:job:{JOB_ID}-prepare", "data")
        func, _, args, _ = json.loads(
            zlib.decompress(raw)
        )  # RQ compresses the job; inside is JSON, not a pickle
        assert (func, args) == ("tm_worker.tasks.prepare", [JOB_ID])
        worker = worker_main.build_worker(redis)
        assert [q.name for q in worker.queues] == ["tm-high", "tm-default"]
        worker.work(burst=True)
        assert job_hash(redis)["error_code"] == "not_implemented"
        assert redis.exists(f"rq:job:{JOB_ID}-prepare") == 1

    def test_the_worker_registers_with_a_short_ttl(self, redis):
        worker = worker_main.build_worker(redis)
        worker.register_birth()
        try:
            assert [w.name for w in Worker.all(connection=redis)] == [worker.name]
            assert 0 < redis.ttl(worker.key) <= worker_main.WORKER_TTL_S + 60  # RQ adds 60 s
        finally:
            worker.register_death()

    def test_run_worker_writes_the_capabilities_then_works(self, redis, worker_env, monkeypatch):
        real = worker_main.build_worker

        class Burst:
            def __init__(self, worker: Worker):
                self.worker = worker

            def work(self) -> bool:
                return self.worker.work(burst=True)

        monkeypatch.setattr(worker_main, "build_worker", lambda conn: Burst(real(conn)))
        assert worker_main.main([], env=worker_env) == 0
        written = json.loads(redis.get("tm:capabilities"))
        assert written["chunk_rows"] == 500
        assert written["jev"]["available"] is False
        assert written["jev_matching"]["available"] is False
        assert written["calibrated"]["available"] is False


# ---- tm-worker smoke, with fake stage tools --------------------------------------------------------------

FAKE_STAGE = textwrap.dedent(
    '''
    """Stands in for one stage tool: records how it was called and writes the files the next stage needs."""
    import json, os, sys
    from pathlib import Path

    kind, log, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    opts = {a: args[i + 1] for i, a in enumerate(args) if a.startswith("--") and i + 1 < len(args)}
    with open(log, "a") as f:
        f.write(json.dumps({"kind": kind, "args": args, "env": sorted(os.environ)}) + "\\n")
    mode_file = Path(log).with_suffix(".mode")
    mode = mode_file.read_text() if mode_file.exists() else ""
    if mode == f"fail-{kind}":
        sys.exit(3)
    if mode == f"hang-{kind}":
        import time
        time.sleep(30)
    if kind == "ingestion":
        out = Path(opts["--output-dir"]); out.mkdir(parents=True)
        for name in ("forbes", "upload_small"):
            (out / f"{name}.csv").write_text("record_id,source,name\\nx,x,x\\n")
        (out / "schema_mapping.csv").write_text("a\\n")
    elif kind == "matching":
        out = Path(opts["--out-dir"]); out.mkdir(parents=True, exist_ok=True)
        for name in ("membership.csv", "pairs.csv", "metrics.json"):
            (out / name).write_text("x")
    elif kind == "fusion" and mode != "no-output":
        out = Path(opts["--out-root"]) / opts["--run-id"]; out.mkdir(parents=True)
        csv_text = {"empty": "_id,name\\n", "multiline": '_id,name\\nc1,"Acme\\nHoldings"\\n'}
        (out / "fused.csv").write_text(csv_text.get(mode, "_id,name\\nc1,Acme\\n"))
        (out / "candidates.csv").write_text("x")
        (out / "run.json").write_text("{}")
    '''
)


@pytest.fixture
def stages(tmp_path, monkeypatch):
    """Fake stage commands (settings), the log of their calls, and a way to pick what they do."""
    script = tmp_path / "fake_stage.py"
    script.write_text(FAKE_STAGE)
    log = tmp_path / "calls.jsonl"

    def settings_for(**extra: str):
        env = {
            "TM_BENCH": str(tmp_path / "bench"),
            "TM_FROZEN_TUNED_RUN": str(tmp_path / "frozen"),
            "TM_INGESTION_CMD": f"{sys.executable} {script} ingestion {log}",
            "TM_MATCHING_CMD": f"{sys.executable} {script} matching {log}",
            "TM_FUSION_CMD": f"{sys.executable} {script} fusion {log}",
            **extra,
        }
        return load_settings(env)

    def calls() -> list[dict]:
        return [json.loads(line) for line in log.read_text().splitlines()]

    def mode(name: str) -> None:
        log.with_suffix(".mode").write_text(name)

    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/secret/creds.json")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
    return settings_for, calls, mode


@pytest.fixture
def fixtures(tmp_path) -> Path:
    base = tmp_path / "fixtures"
    data = base / "baseline_small" / "data"
    data.mkdir(parents=True)
    (data / "forbes.csv").write_text("forbes_url,company\nhttp://f/1,Acme\n")
    (data / "forbes_metadata.json").write_text("{}")
    (base / "baseline_small" / "schema_mapping.csv").write_text(
        "source_dataset,source_column,target_dataset,target_column,score,notes\n"
        "forbes,forbes_url,target_schema,id,0.95,llm_based_matching\n"
        "forbes,company,target_schema,name,0.95,llm_based_matching\n"
        "upload_small,stale,target_schema,city,0.95,llm_based_matching\n"
    )
    (base / "upload_small.csv").write_text("Company ID,Company Name\n1,Acme\nupload_small:2,Globex\n")
    (base / "upload_small_spec.json").write_text(
        json.dumps(
            {
                "source_name": "upload_small",
                "mappings": [
                    {"source_column": "Company ID", "target_column": "id"},
                    {"source_column": "Company Name", "target_column": "name"},
                ],
            }
        )
    )
    return base


def flag_values(call: dict, flag: str) -> list[str]:
    args = call["args"]
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class TestSmoke:
    def test_runs_the_three_stages_in_order_and_reports_ok(self, stages, fixtures, tmp_path, capsys):
        settings_for, calls, _ = stages
        assert smoke.run_smoke(settings_for(), fixtures, None) == 0
        assert [c["kind"] for c in calls()] == ["ingestion", "matching", "fusion"]
        out = capsys.readouterr().out
        assert out.startswith("smoke: ok") and "fused.csv has 1 rows" in out

    def test_the_inputs_are_laid_out_like_a_job(self, stages, fixtures, tmp_path):
        settings_for, _, _ = stages
        work = tmp_path / "work"
        assert smoke.run_smoke(settings_for(), fixtures, work) == 0
        job = work / "job"
        upload = list(csv.DictReader((job / "input" / "data" / "upload_small.csv").open()))
        assert [r["Company ID"] for r in upload] == ["upload_small:1", "upload_small:2"]
        assert (job / "input" / "data" / "forbes.csv").is_file()
        mapping = list(csv.DictReader((job / "input" / "schema_mapping.csv").open()))
        mine = [r for r in mapping if r["source_dataset"] == "upload_small"]
        assert [(r["source_column"], r["target_column"], r["notes"]) for r in mine] == [
            ("Company ID", "id", "confirmed"),
            ("Company Name", "name", "confirmed"),
        ]
        assert len([r for r in mapping if r["source_dataset"] == "forbes"]) == 2
        assert (job / "labels-empty").is_dir() and not list((job / "labels-empty").iterdir())

    def test_matching_gets_no_gold_and_fusion_runs_without_a_split(self, stages, fixtures, tmp_path):
        settings_for, calls, _ = stages
        smoke.run_smoke(settings_for(), fixtures, tmp_path / "work")
        _, matching, fusion = calls()
        assert flag_values(matching, "--labels-dir")[0].endswith("labels-empty")
        assert matching["args"][0] == "all" and flag_values(matching, "--workers") == ["1"]
        assert flag_values(fusion, "--split") == ["none"]
        assert flag_values(fusion, "--clusters") == ["pipeline"]
        assert flag_values(fusion, "--from-run") == [str(tmp_path / "frozen")]
        assert flag_values(fusion, "--added-source") == ["upload_small"]
        assert flag_values(fusion, "--started-from") == ["app"]

    def test_the_stage_tools_never_see_the_credentials(self, stages, fixtures):
        settings_for, calls, _ = stages
        smoke.run_smoke(settings_for(), fixtures, None)
        for call in calls():
            assert "GOOGLE_APPLICATION_CREDENTIALS" not in call["env"]
            assert "OPENROUTER_API_KEY" not in call["env"]
            assert "PATH" in call["env"]

    @pytest.mark.parametrize("stage", ["ingestion", "matching", "fusion"])
    def test_a_failing_stage_fails_the_smoke_and_stops_there(self, stages, fixtures, capsys, stage):
        settings_for, calls, mode = stages
        mode(f"fail-{stage}")
        assert smoke.run_smoke(settings_for(), fixtures, None) == 1
        assert f"{stage} exited with code 3" in capsys.readouterr().out
        assert calls()[-1]["kind"] == stage

    def test_a_missing_fused_csv_fails_the_smoke(self, stages, fixtures, capsys):
        settings_for, _, mode = stages
        mode("no-output")
        assert smoke.run_smoke(settings_for(), fixtures, None) == 1
        assert "fusion wrote no fused.csv, candidates.csv, run.json" in capsys.readouterr().out

    def test_an_empty_fused_csv_fails_the_smoke(self, stages, fixtures, capsys):
        settings_for, _, mode = stages
        mode("empty")
        assert smoke.run_smoke(settings_for(), fixtures, None) == 1
        assert "no rows" in capsys.readouterr().out

    def test_a_value_spanning_lines_counts_as_one_row(self, stages, fixtures, capsys):
        settings_for, _, mode = stages
        mode("multiline")
        assert smoke.run_smoke(settings_for(), fixtures, None) == 0
        assert "fused.csv has 1 rows" in capsys.readouterr().out

    def test_an_earlier_run_in_the_work_folder_asks_for_an_empty_one(
        self, stages, fixtures, tmp_path, capsys
    ):
        settings_for, calls, _ = stages
        kept = tmp_path / "kept"
        assert smoke.run_smoke(settings_for(), fixtures, kept) == 0
        capsys.readouterr()
        before = len(calls())
        assert smoke.run_smoke(settings_for(), fixtures, kept) == 1
        assert "use an empty --work-dir" in capsys.readouterr().out
        assert len(calls()) == before
        assert (kept / "job" / "staging").is_dir()

    def test_a_stage_past_its_timeout_fails_the_smoke(self, stages, fixtures, capsys):
        settings_for, _, mode = stages
        mode("hang-ingestion")
        assert smoke.run_smoke(settings_for(TM_TIMEOUT_CHUNK_S="1"), fixtures, None) == 1
        assert "ingestion did not finish within 1 s" in capsys.readouterr().out

    def test_a_stage_that_cannot_start_fails_the_smoke(self, stages, fixtures, capsys):
        settings_for, _, _ = stages
        assert smoke.run_smoke(settings_for(TM_INGESTION_CMD="/no/such/tool"), fixtures, None) == 1
        assert "ingestion could not start" in capsys.readouterr().out

    def test_missing_fixtures_fail_the_smoke(self, stages, tmp_path, capsys):
        settings_for, _, _ = stages
        assert smoke.run_smoke(settings_for(), tmp_path / "nothing", None) == 1
        assert "FAILED" in capsys.readouterr().out

    def test_a_temporary_work_folder_is_removed_and_a_named_one_is_kept(self, stages, fixtures, tmp_path):
        settings_for, _, _ = stages
        before = {p.name for p in Path(tempfile.gettempdir()).glob("tm-smoke-*")}
        smoke.run_smoke(settings_for(), fixtures, None)
        assert {p.name for p in Path(tempfile.gettempdir()).glob("tm-smoke-*")} == before
        kept = tmp_path / "kept"
        smoke.run_smoke(settings_for(), fixtures, kept)
        assert (kept / "job" / "staging").is_dir()

    def test_the_upload_must_have_the_id_column(self, tmp_path):
        upload = tmp_path / "u.csv"
        upload.write_text("a,b\n1,2\n")
        with pytest.raises(smoke.SmokeError, match="no column 'id'"):
            smoke.prefix_ids(upload, "id", "src", tmp_path / "out.csv")

    def test_the_command_line_runs_the_smoke(self, stages, fixtures, capsys, monkeypatch):
        settings_for, calls, _ = stages
        env = {"TM_BENCH": "/b", "TM_INGESTION_CMD": " ".join(settings_for().ingestion_cmd)}
        env |= {"TM_MATCHING_CMD": " ".join(settings_for().matching_cmd)}
        env |= {"TM_FUSION_CMD": " ".join(settings_for().fusion_cmd), "TM_FROZEN_TUNED_RUN": "/f"}
        assert worker_main.main(["smoke", "--fixtures", str(fixtures)], env=env) == 0
        assert len(calls()) == 3

    def test_the_smoke_needs_fixtures(self):
        with pytest.raises(SystemExit):
            worker_main.parse_args(["smoke"])


def test_the_command_runs_as_a_module_and_shows_its_help():
    done = subprocess.run(
        [sys.executable, "-c", "import sys; from tm_worker.main import main; sys.exit(main(['--help']))"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert "smoke" in done.stdout


def test_a_dead_redis_stops_the_worker_start(monkeypatch):
    monkeypatch.setattr(worker_main.time, "sleep", lambda seconds: None)
    with pytest.raises(SystemExit, match="30 tries"):
        worker_main.main([], env={"TM_REDIS_URL": f"redis://127.0.0.1:{free_port()}/0"})
