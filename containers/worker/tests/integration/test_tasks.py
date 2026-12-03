"""The three jobs end to end on fake stage tools: order, fan-in, failures, duplicates and guards."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import jsonschema
import pytest

from tm_worker import inputs, publish, stages, tasks
from tm_worker.settings import load_settings
from tm_worker.state import Ctx, fail_job

SHARED = Path(__file__).resolve().parents[4] / "docs" / "shared_formats"
RECORD_SCHEMA = json.loads((SHARED / "job_record.schema.json").read_text())
CHUNK_SCHEMA = json.loads((SHARED / "job_chunk.schema.json").read_text())
SPEC_SCHEMA = json.loads((SHARED / "job_spec.schema.json").read_text())


def flag(call: dict, name: str) -> list[str]:
    args = call["args"]
    return [args[i + 1] for i, a in enumerate(args) if a == name]


def secret_free(world, job_id: str) -> None:
    """No stderr, path or secret ever reaches Redis."""
    dump = json.dumps({k.decode(): v.decode() for k, v in world.redis.hgetall(f"tm:job:{job_id}").items()})
    dump += json.dumps(
        {k.decode(): v.decode() for k, v in world.redis.hgetall(f"tm:job:{job_id}:chunks").items()}
    )
    for text in ("SECRET-DETAIL", "/private/path", "/secret/creds.json", "fake-key-123", str(world.root)):
        assert text not in dump


class TestHappyPath:
    def test_a_three_chunk_job_succeeds_with_the_right_stage_order(self, world, monkeypatch):
        job_id = world.make_job(rows=450)
        seen = []
        real = stages.run_stage

        def spy(stage, cmd, env, timeout_s, log_path):
            seen.append((stage.name, world.record(job_id)["stage"]))
            return real(stage, cmd, env, timeout_s, log_path)

        monkeypatch.setattr(stages, "run_stage", spy)
        world.work()
        assert seen == [
            ("ingestion", "preparing"),
            ("matching", "matching"),
            ("matching", "matching"),
            ("matching", "matching"),
            ("merge", "merging"),
            ("fusion", "fusing"),
        ]
        record = world.record(job_id)
        jsonschema.validate(record, RECORD_SCHEMA)
        assert (record["state"], record["stage"], record["chunks_total"]) == ("succeeded", "done", "3")
        assert record["started_at"].endswith("Z") and record["finished_at"].endswith("Z")
        assert "error_code" not in record
        for entry in world.chunks(job_id).values():
            jsonschema.validate(entry, CHUNK_SCHEMA)
            assert entry["state"] == "succeeded" and entry["worker"] and entry["finished_at"].endswith("Z")
        assert world.redis.smembers(f"tm:job:{job_id}:ok") == {b"0", b"1", b"2"}
        merge = world.calls("merge")[0]
        assert [Path(p).name for p in merge["args"][2:5]] == ["000", "001", "002"]

    def test_the_run_is_published_under_its_id_with_its_three_files(self, world):
        job_id = world.make_job(rows=5)
        world.work()
        record = world.record(job_id)
        created = record["created_at"].replace("-", "").replace(":", "").replace("T", "-").rstrip("Z")
        assert record["run_id"] == f"upload-{created}-{job_id[:8]}"
        run = world.app_runs / record["run_id"]
        assert sorted(p.name for p in run.iterdir()) == ["candidates.csv", "fused.csv", "run.json"]
        assert json.loads((run / "run.json").read_text())["added_source"] == "acme_list"
        assert not (world.jobs / job_id / "staging" / record["run_id"]).exists()

    def test_one_chunk_copies_chunk_000_and_never_calls_merge(self, world):
        job_id = world.make_job(rows=5)
        world.work()
        assert world.record(job_id)["state"] == "succeeded"
        assert world.calls("merge") == []
        merged = world.jobs / job_id / "matching"
        chunk = world.jobs / job_id / "chunks" / "000" / "matching"
        for name in ("membership.csv", "pairs.csv", "metrics.json"):
            assert (merged / name).read_bytes() == (chunk / name).read_bytes()

    def test_the_stage_output_goes_to_the_job_logs(self, world):
        job_id = world.make_job(rows=450)
        world.set_control(exit={"match:001": 1})
        world.work()
        logs = world.jobs / job_id / "logs"
        assert "SECRET-DETAIL" in (logs / "chunk-001.log").read_text()
        assert {p.name for p in logs.iterdir()} >= {"prepare.log", "chunk-000.log", "chunk-001.log"}


class TestArguments:
    def test_matching_gets_no_gold_and_fusion_runs_without_a_split(self, world):
        job_id = world.make_job(rows=450)
        world.work()
        job = world.jobs / job_id
        for call in world.calls("match"):
            assert flag(call, "--labels-dir") == [str(job / "labels-empty")]
            assert flag(call, "--workers") == ["1"] and flag(call, "--model-store") == [str(world.models)]
            assert call["args"][0] == "all"
        (fusion,) = world.calls("fusion")
        assert flag(fusion, "--split") == ["none"] and flag(fusion, "--clusters") == ["pipeline"]
        assert flag(fusion, "--from-run") == [str(world.root / "frozen")]
        assert flag(fusion, "--added-source") == ["acme_list"] and flag(fusion, "--started-from") == ["app"]
        for call in world.calls():
            assert "test" not in flag(call, "--split")
        (ingest,) = world.calls("ingestion")
        assert flag(ingest, "--data-dir") == [str(job / "input" / "data")]

    def test_a_jev_job_gets_the_jev_commands_the_budget_and_the_key_only_in_the_environment(
        self, world, monkeypatch
    ):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        monkeypatch.setenv("TM_JEV_MAX_USD_PER_RUN", "1.0")
        job_id = world.make_job(rows=450, matching="jev", fusion="jev")
        world.work()
        assert world.record(job_id)["state"] == "succeeded"
        job = world.jobs / job_id
        jev = world.calls("jev-match")
        assert [flag(c, "--chunk-dir") for c in jev] == [[str(job / "chunks" / f"{k:03d}")] for k in range(3)]
        for c in jev:
            assert flag(c, "--max-usd") == ["0.133333"] and flag(c, "--max-candidates") == ["5"]
            assert flag(c, "--added-source") == ["acme_list"]
            assert "OPENROUTER_API_KEY" in c["env"]
        (merge,) = world.calls("merge")
        assert flag(merge, "--jev-cutoff") == ["0.5"]
        (fusion,) = world.calls("fusion")
        assert flag(fusion, "--method") == ["jev"] and flag(fusion, "--jev-max-usd") == ["0.600000"]
        assert flag(fusion, "--jev-cache") == [str(world.root / "jev-cache" / "fusion-cache.jsonl")]
        assert "OPENROUTER_API_KEY" in fusion["env"]
        for call in world.calls():
            assert "fake-key-123" not in json.dumps(call["args"])
        for call in world.calls("ingestion") + world.calls("match") + world.calls("merge"):
            assert "OPENROUTER_API_KEY" not in call["env"]

    def test_a_one_chunk_jev_job_still_calls_merge(self, world, monkeypatch):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        job_id = world.make_job(rows=5, matching="jev", fusion="tuned")
        world.work()
        assert world.record(job_id)["state"] == "succeeded"
        assert len(world.calls("merge")) == 1

    def test_jev_fusion_with_splink_matching_needs_no_merge_for_one_chunk(self, world, monkeypatch):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        world.make_job(rows=5, matching="splink", fusion="jev")
        world.work()
        assert world.calls("merge") == [] and world.calls("jev-match") == []

    def test_the_calibrated_method_passes_its_model(self, world):
        (world.root / "logreg").mkdir()
        world.make_job(rows=5, fusion="calibrated")
        world.work()
        (fusion,) = world.calls("fusion")
        assert flag(fusion, "--method") == ["calibrated"] and flag(fusion, "--model") == [
            str(world.root / "logreg")
        ]


class TestJevFailures:
    @pytest.mark.parametrize(
        ("exit_code", "code"),
        [(3, "jev_budget_exceeded"), (4, "jev_unavailable"), (5, "jev_error"), (1, "matching_failed")],
    )
    def test_jev_matching_exits_map_to_their_codes(self, world, monkeypatch, exit_code, code):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        job_id = world.make_job(rows=5, matching="jev")
        world.set_control(exit={"jev-match": exit_code})
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == ("failed", code, "matching")
        assert world.chunks(job_id)[0]["error_code"] == code
        secret_free(world, job_id)

    def test_jev_fusion_budget_exit_maps_to_its_code(self, world, monkeypatch):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        job_id = world.make_job(rows=5, fusion="jev")
        world.set_control(exit={"fusion": 3})
        world.work()
        record = world.record(job_id)
        assert (record["error_code"], record["stage"]) == ("jev_budget_exceeded", "fusing")
        assert not world.app_runs.exists()

    def test_a_jev_job_fails_at_once_when_jev_is_off_or_has_no_key(self, world, monkeypatch):
        job_id = world.make_job(rows=5, matching="jev")
        world.work()
        assert world.record(job_id)["error_code"] == "jev_unavailable"
        assert world.calls() == []  # before any long work
        monkeypatch.setenv("TM_JEV_ENABLED", "true")  # on, but no key
        other = world.make_job(rows=5, fusion="jev")
        world.work()
        assert world.record(other)["error_code"] == "jev_unavailable"

    def test_a_chunk_that_wrote_no_jev_files_fails_with_jev_error(self, world, monkeypatch):
        monkeypatch.setenv("TM_JEV_ENABLED", "true")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        job_id = world.make_job(rows=5, matching="jev")
        world.set_control(skip=["jev-match"])
        world.work()
        assert world.record(job_id)["error_code"] == "jev_error"

    def test_calibrated_without_its_model_fails_at_once(self, world):
        job_id = world.make_job(rows=5, fusion="calibrated")
        world.work()
        assert world.record(job_id)["error_code"] == "fusion_failed"
        assert world.calls() == []

    def test_a_missing_matching_output_fails_the_chunk(self, world):
        job_id = world.make_job(rows=5)
        world.set_control(skip=["match"])
        world.work()
        assert world.record(job_id)["error_code"] == "matching_failed"


class TestFanIn:
    def test_two_chunks_finishing_together_enqueue_reduce_once(self, world):
        job_id = world.make_job(rows=450)
        world.set_control(sleep={"match:000": 1, "match:001": 1, "match:002": 1})
        tasks.prepare(job_id)
        threads = [threading.Thread(target=tasks.match_chunk, args=(job_id, k)) for k in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert world.reduces(job_id) == [f"{job_id}-reduce"]
        assert world.redis.get(f"tm:job:{job_id}:claim:reduce-enqueue") == b"1"

    def test_sixteen_threads_finishing_the_last_chunk_enqueue_reduce_once(self, world):
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        ctx = Ctx(load_settings())
        results = []
        barrier = threading.Barrier(16)

        def finish() -> None:
            barrier.wait()
            results.append(tasks.finish_chunk(ctx, job_id, 0))

        threads = [threading.Thread(target=finish) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count(True) == 1
        assert world.reduces(job_id) == [f"{job_id}-reduce"]

    def test_a_chunk_delivered_twice_runs_once_and_enqueues_reduce_once(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        for k in (0, 1, 2, 0, 1, 2, 2):
            tasks.match_chunk(job_id, k)
        assert len(world.calls("match")) == 3
        assert world.reduces(job_id) == [f"{job_id}-reduce"]

    def test_a_redis_error_while_queueing_reduce_is_logged_and_reconcile_finds_the_job(
        self, world, monkeypatch
    ):
        from redis.exceptions import RedisError

        from tm_worker.reconcile import Reconciler

        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)

        def refuse(ctx, job):
            raise RedisError("gone")

        monkeypatch.setattr(tasks, "enqueue_reduce", refuse)
        tasks.match_chunk(job_id, 0)  # the chunk succeeded; only the enqueue failed
        assert world.chunks(job_id)[0]["state"] == "succeeded"
        assert (
            world.redis.get(f"tm:job:{job_id}:claim:reduce-enqueue") == b"1" and world.reduces(job_id) == []
        )
        with Ctx(load_settings()) as ctx:
            rec = Reconciler(ctx)
            assert rec.run_pass() == [] and rec.run_pass() == [job_id]
        assert world.record(job_id)["error_code"] == "worker_lost"

    def test_a_chunk_that_is_not_the_last_does_not_enqueue_reduce(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        tasks.match_chunk(job_id, 0)
        tasks.match_chunk(job_id, 1)
        assert world.reduces(job_id) == []
        assert world.redis.exists(f"tm:job:{job_id}:claim:reduce-enqueue") == 0

    def test_reduce_started_twice_runs_once(self, world):
        job_id = world.make_job(rows=5)
        world.work()
        calls = len(world.calls("fusion"))
        tasks.reduce(job_id)
        assert len(world.calls("fusion")) == calls


class TestFailures:
    def test_a_failure_in_chunk_2_fails_the_job_and_skips_the_later_chunks(self, world):
        job_id = world.make_job(rows=800)  # four chunks
        world.set_control(exit={"match:002": 1})
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["stage"], record["error_code"]) == (
            "failed",
            "matching",
            "matching_failed",
        )
        assert record["error_message"] == "Matching failed."
        assert {k: v["state"] for k, v in world.chunks(job_id).items()} == {
            0: "succeeded",
            1: "succeeded",
            2: "failed",
            3: "skipped",
        }
        assert world.chunks(job_id)[2]["error_code"] == "matching_failed"
        assert (
            world.queue("tm-high").job_ids == []
            and world.redis.exists(f"tm:job:{job_id}:claim:reduce-enqueue") == 0
        )
        assert not world.app_runs.exists() and world.calls("merge") == [] and world.calls("fusion") == []
        jsonschema.validate(record, RECORD_SCHEMA)
        secret_free(world, job_id)

    @pytest.mark.parametrize(
        ("control", "code", "stage"),
        [
            ({"exit": {"ingestion": 1}}, "ingestion_failed", "preparing"),
            ({"exit": {"merge": 1}}, "merge_failed", "merging"),
            ({"exit": {"fusion": 1}}, "fusion_failed", "fusing"),
        ],
    )
    def test_each_stage_failure_names_its_code_and_stage(self, world, control, code, stage):
        job_id = world.make_job(rows=450)
        world.set_control(**control)
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == ("failed", code, stage)
        assert "error_message" in record and len(record["error_message"]) <= 500
        secret_free(world, job_id)

    def test_a_failed_step_raises_so_rqs_failed_registry_shows_it(self, world):
        job_id = world.make_job(rows=5)
        world.set_control(exit={"ingestion": 1})
        world.work()
        assert f"{job_id}-prepare" in world.queue("tm-high").failed_job_registry.get_job_ids()

    def test_a_job_failed_while_its_chunks_run_gets_no_reduce_and_a_reduce_by_hand_publishes_nothing(
        self, world
    ):
        job_id = world.make_job(rows=450)
        world.set_control(sleep={"match:000": 1.5, "match:001": 1.5, "match:002": 1.5})
        tasks.prepare(job_id)
        threads = [threading.Thread(target=tasks.match_chunk, args=(job_id, k)) for k in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.6)  # the chunks are running
        with Ctx(load_settings()) as ctx:
            assert fail_job(ctx, job_id, "worker_lost") is True
        for t in threads:
            t.join()
        assert {v["state"] for v in world.chunks(job_id).values()} == {"succeeded"}  # they finished anyway
        assert world.reduces(job_id) == []  # but no reduce
        assert world.redis.exists(f"tm:job:{job_id}:claim:reduce-enqueue") == 0
        tasks.reduce(job_id)  # by hand
        assert world.calls("merge") == [] and world.calls("fusion") == []
        assert not world.app_runs.exists()
        record = world.record(job_id)
        assert (record["state"], record["error_code"]) == ("failed", "worker_lost")

    def test_reduce_does_nothing_before_every_chunk_is_done_and_leaves_the_real_one_its_claim(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        tasks.match_chunk(job_id, 0)
        tasks.reduce(job_id)  # too early
        assert world.redis.exists(f"tm:job:{job_id}:claim:reduce") == 0
        tasks.match_chunk(job_id, 1)
        tasks.match_chunk(job_id, 2)
        world.work()
        assert world.record(job_id)["state"] == "succeeded"

    def test_a_chunk_starting_after_the_job_failed_marks_itself_skipped(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        with Ctx(load_settings()) as ctx:
            fail_job(ctx, job_id, "stage_timeout", "matching")
        tasks.match_chunk(job_id, 1)
        assert world.chunks(job_id)[1]["state"] == "skipped" and world.calls("match") == []

    def test_reduce_is_refused_when_an_error_code_is_set_even_if_the_state_says_running(self, world):
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        tasks.match_chunk(job_id, 0)
        world.redis.hset(f"tm:job:{job_id}", "error_code", "matching_failed")
        world.work()
        assert world.calls("fusion") == [] and not world.app_runs.exists()

    @pytest.mark.parametrize(
        ("target", "code", "stage"),
        [
            ("inputs.split_chunks", "ingestion_failed", "preparing"),
            ("stages.match_cmd", "matching_failed", "matching"),
            ("stages.merge_cmd", "merge_failed", "merging"),
            ("stages.fuse_cmd", "fusion_failed", "fusing"),
            ("publish.rename_into", "publish_failed", "publishing"),
        ],
    )
    def test_an_unexpected_exception_becomes_the_stage_failure_with_its_traceback_in_the_job_log_only(
        self, world, monkeypatch, target, code, stage
    ):
        module, name = target.split(".")
        owner = {"inputs": inputs, "stages": stages, "publish": publish}[module]

        def boom(*args, **kwargs):
            raise RuntimeError("boom-detail /internal/path")

        monkeypatch.setattr(owner, name, boom)
        job_id = world.make_job(rows=450)
        world.work()
        record = world.record(job_id)
        assert (record["state"], record["error_code"], record["stage"]) == ("failed", code, stage)
        assert "boom-detail" not in json.dumps(record) and "/internal/path" not in json.dumps(record)
        step = {"preparing": "prepare", "matching": "chunk-000", "merging": "reduce", "fusing": "reduce"}.get(
            stage, "reduce"
        )
        assert "RuntimeError: boom-detail" in (world.jobs / job_id / "logs" / f"{step}.log").read_text()
        secret_free(world, job_id)


class TestPrepareGuards:
    def test_a_second_prepare_changes_nothing(self, world):
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        first = world.record(job_id)
        calls = len(world.calls())
        tasks.prepare(job_id)
        assert world.record(job_id) == first and len(world.calls()) == calls

    def test_prepare_returns_at_once_unless_the_job_is_queued(self, world):
        job_id = world.make_job(rows=5)
        with Ctx(load_settings()) as ctx:
            fail_job(ctx, job_id, "worker_lost")
        tasks.prepare(job_id)
        assert world.calls() == [] and world.record(job_id)["state"] == "failed"
        assert world.redis.exists(f"tm:job:{job_id}:claim:prepare") == 0

    def test_a_job_with_no_record_is_left_alone(self, world):
        tasks.prepare("0123456789abcdef")
        assert world.redis.exists("tm:job:0123456789abcdef") == 0 and world.calls() == []

    def test_prepare_stops_before_queueing_chunks_when_the_job_failed_meanwhile(self, world, monkeypatch):
        job_id = world.make_job(rows=450)
        real = inputs.split_chunks

        def split_then_fail(*args):
            sizes = real(*args)
            with Ctx(load_settings()) as ctx:
                fail_job(ctx, job_id, "worker_lost")
            return sizes

        monkeypatch.setattr(inputs, "split_chunks", split_then_fail)
        tasks.prepare(job_id)
        assert world.queue("tm-default").job_ids == []
        assert "chunks_total" not in world.record(job_id)

    def test_a_missing_spec_fails_the_job(self, world):
        job_id = world.make_job(rows=5)
        (world.jobs / job_id / "spec.json").unlink()
        with pytest.raises(inputs.InputError):
            tasks.prepare(job_id)
        assert world.record(job_id)["error_code"] == "ingestion_failed"


class TestEnqueue:
    def test_each_enqueued_rq_job_has_the_right_function_arguments_id_queue_and_timeout(self, world):
        job_id = world.make_job(rows=450)
        prepare = world.rq_job(f"{job_id}-prepare")
        assert (prepare.func_name, list(prepare.args), prepare.origin, prepare.timeout) == (
            "tm_worker.tasks.prepare",
            [job_id],
            "tm-high",
            1200,
        )
        tasks.prepare(job_id)
        for k in range(3):
            chunk = world.rq_job(f"{job_id}-chunk-{k:03d}")
            assert (chunk.func_name, list(chunk.args), chunk.origin, chunk.timeout) == (
                "tm_worker.tasks.match_chunk",
                [job_id, k],
                "tm-default",
                2400,
            )
            assert (chunk.result_ttl, chunk.failure_ttl) == (86400, 604800)
        for k in range(3):
            tasks.match_chunk(job_id, k)
        reduce = world.rq_job(f"{job_id}-reduce")
        assert (reduce.func_name, list(reduce.args), reduce.origin, reduce.timeout) == (
            "tm_worker.tasks.reduce",
            [job_id],
            "tm-high",
            2400,
        )

    def test_enqueue_prepare_uses_the_same_call_as_the_api(self, world):
        with Ctx(load_settings()) as ctx:
            tasks.enqueue_prepare(ctx, "3f9a1c7e5b2d4a60")
        job = world.rq_job("3f9a1c7e5b2d4a60-prepare")
        assert (job.func_name, list(job.args), job.origin, job.timeout) == (
            "tm_worker.tasks.prepare",
            ["3f9a1c7e5b2d4a60"],
            "tm-high",
            1200,
        )
        assert (job.result_ttl, job.failure_ttl) == (86400, 604800)

    def test_the_timeouts_follow_the_settings(self, world, monkeypatch):
        monkeypatch.setenv("TM_TIMEOUT_CHUNK_S", "301")
        monkeypatch.setenv("TM_TIMEOUT_REDUCE_S", "302")
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        tasks.match_chunk(job_id, 0)
        assert world.rq_job(f"{job_id}-chunk-000").timeout == 301
        assert world.rq_job(f"{job_id}-reduce").timeout == 302

    def test_redis_holds_only_json_never_pickled_python(self, world):
        job_id = world.make_job(rows=5)
        import zlib

        func, _, args, _ = json.loads(zlib.decompress(world.redis.hget(f"rq:job:{job_id}-prepare", "data")))
        assert (func, args) == ("tm_worker.tasks.prepare", [job_id])


class TestCleanup:
    def test_after_success_the_chunks_normalized_folders_and_the_upload_models_are_gone(self, world):
        job_id = world.make_job(rows=450)
        world.work()
        job = world.jobs / job_id
        assert world.record(job_id)["state"] == "succeeded"
        assert not list(job.glob("chunks/*/normalized"))
        assert len(list(job.glob("chunks/*/matching"))) == 3  # the rest of a chunk stays
        assert (job / "normalized" / "acme_list.csv").is_file() and (job / "logs").is_dir()
        left = sorted(p.parent.name + "/" + p.name for p in world.models.glob("*/*"))
        assert left == [
            "dbpedia__forbes/sharedbenchmarkkey"
        ]  # a benchmark pair's model is shared, so it stays

    def test_a_failed_job_keeps_both_so_retry_can_reuse_them(self, world):
        job_id = world.make_job(rows=450)
        world.set_control(exit={"fusion": 1})
        world.work()
        job = world.jobs / job_id
        assert len(list(job.glob("chunks/*/normalized"))) == 3
        assert any("acme_list" in p.parent.name for p in world.models.glob("*/*"))


class TestHooks:
    def test_the_fail_once_hook_fails_fusion_for_its_source_on_a_first_run_only(self, world, monkeypatch):
        monkeypatch.setenv("TM_TEST_HOOKS", "1")
        monkeypatch.setenv("TM_TEST_FAIL_ONCE_SOURCE", "fail_once")
        first = world.make_job(rows=5, source="fail_once")
        retry = world.make_job(rows=5, source="fail_once", retry_of=first)
        other = world.make_job(rows=5, source="something_else")
        world.work()
        assert world.record(first)["error_code"] == "fusion_failed"
        assert world.record(first)["stage"] == "fusing"
        assert world.record(retry)["state"] == "succeeded"
        assert world.record(other)["state"] == "succeeded"

    def test_the_slow_hook_makes_each_chunk_of_its_source_wait(self, world, monkeypatch):
        monkeypatch.setenv("TM_TEST_HOOKS", "1")
        monkeypatch.setenv("TM_TEST_SLOW_SOURCE", "slow_me")
        monkeypatch.setenv("TM_TEST_DELAY_S", "7")
        slept = []
        monkeypatch.setattr(tasks, "hook_delay", slept.append)
        slow = world.make_job(rows=450, source="slow_me")
        fast = world.make_job(rows=5, source="fast_one")
        world.work()
        assert slept == [7.0, 7.0, 7.0]
        assert world.record(slow)["state"] == "succeeded" and world.record(fast)["state"] == "succeeded"

    def test_the_hooks_do_nothing_without_the_switch(self, world, monkeypatch):
        monkeypatch.setenv("TM_TEST_FAIL_ONCE_SOURCE", "fail_once")
        monkeypatch.setenv("TM_TEST_SLOW_SOURCE", "fail_once")
        monkeypatch.setenv("TM_TEST_DELAY_S", "7")
        slept = []
        monkeypatch.setattr(tasks, "hook_delay", slept.append)
        job_id = world.make_job(rows=5, source="fail_once")
        world.work()
        assert slept == [] and world.record(job_id)["state"] == "succeeded"
