"""The stage command arrays, exit-code mapping and the subprocess runner."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tm_worker import stages
from tm_worker.settings import load_settings
from tm_worker.stages import StepFailed

JOB = Path("/data/jobs/3f9a1c7e5b2d4a60")


def settings(**env: str):
    return load_settings({"TM_BENCH": "/data/raw/madi", "TM_FROZEN_TUNED_RUN": "/frozen", **env})


def flag(cmd: list, name: str) -> list[str]:
    return [str(cmd[i + 1]) for i, c in enumerate(cmd) if c == name]


class TestCommands:
    def test_ingestion(self):
        cmd = stages.ingest_cmd(settings(), JOB)
        assert [str(c) for c in cmd[:2]] == ["/opt/venvs/ingestion/bin/python", "/opt/ingestion/cli.py"]
        assert flag(cmd, "--input-dir") == ["/data/raw/madi/use cases/companies/base/input"]
        assert flag(cmd, "--data-dir") == [f"{JOB}/input/data"]
        assert flag(cmd, "--mapping") == [f"{JOB}/input/schema_mapping.csv"]
        assert flag(cmd, "--output-dir") == [f"{JOB}/normalized"]

    def test_matching_a_chunk_uses_no_gold_labels_and_one_worker(self):
        cmd = stages.match_cmd(settings(), JOB, 2)
        assert str(cmd[2]) == "all"
        assert flag(cmd, "--normalized-dir") == [f"{JOB}/chunks/002/normalized"]
        assert flag(cmd, "--labels-dir") == [f"{JOB}/labels-empty"]
        assert flag(cmd, "--out-dir") == [f"{JOB}/chunks/002/matching"]
        assert flag(cmd, "--model-store") == ["/data/matching-models"]
        assert flag(cmd, "--workers") == ["1"]
        assert flag(cmd, "--schema") == [
            "/data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json"
        ]

    def test_merge_lists_the_chunks_in_order(self):
        cmd = stages.merge_cmd(settings(), JOB, 3, "acme_list", jev=False)
        assert str(cmd[2]) == "merge"
        assert flag(cmd, "--chunk-dirs") == [f"{JOB}/chunks/000"]  # the first of the three that follow it
        at = [str(c) for c in cmd].index("--chunk-dirs")
        assert [str(c) for c in cmd[at + 1 : at + 4]] == [f"{JOB}/chunks/00{k}" for k in range(3)]
        assert flag(cmd, "--normalized-dir") == [f"{JOB}/normalized"]
        assert flag(cmd, "--labels-dir") == [f"{JOB}/labels-empty"]
        assert flag(cmd, "--out-dir") == [f"{JOB}/matching"]
        assert flag(cmd, "--added-source") == ["acme_list"]
        assert "--jev-cutoff" not in cmd

    def test_merge_gets_the_provisional_jev_cutoff_for_jev_matching(self):
        cmd = stages.merge_cmd(settings(), JOB, 1, "acme_list", jev=True)
        assert flag(cmd, "--jev-cutoff") == ["0.5"]

    def test_fusion_tuned_takes_the_frozen_rules_and_no_split(self):
        cmd = stages.fuse_cmd(settings(), JOB, "upload-20261130-140509-3f9a1c7e", "acme_list", "tuned")
        assert [str(c) for c in cmd[:3]] == ["/opt/venvs/fusion/bin/fusion-run", "--method", "tuned"]
        assert flag(cmd, "--split") == ["none"] and flag(cmd, "--clusters") == ["pipeline"]
        assert flag(cmd, "--from-run") == ["/frozen"]
        assert flag(cmd, "--bench") == ["/data/raw/madi"]
        assert flag(cmd, "--membership") == [f"{JOB}/matching/membership.csv"]
        assert flag(cmd, "--pairs") == [f"{JOB}/matching/pairs.csv"]
        assert flag(cmd, "--out-root") == [f"{JOB}/staging"]
        assert flag(cmd, "--run-id") == ["upload-20261130-140509-3f9a1c7e"]
        assert flag(cmd, "--added-source") == ["acme_list"] and flag(cmd, "--started-from") == ["app"]
        assert "--model" not in cmd and "--jev-max-usd" not in cmd

    def test_fusion_calibrated_takes_the_model_instead_of_the_rules(self):
        cmd = stages.fuse_cmd(
            settings(TM_CALIBRATED_MODEL_DIR="/m/logreg"), JOB, "r", "acme_list", "calibrated"
        )
        assert flag(cmd, "--method") == ["calibrated"] and flag(cmd, "--model") == ["/m/logreg"]
        assert "--from-run" not in cmd
        assert flag(cmd, "--split") == ["none"]

    def test_fusion_jev_gets_sixty_percent_of_the_budget_and_the_shared_cache(self):
        cmd = stages.fuse_cmd(settings(TM_JEV_CACHE_DIR="/data/jev"), JOB, "r", "acme_list", "jev")
        assert flag(cmd, "--method") == ["jev"] and flag(cmd, "--from-run") == ["/frozen"]
        assert flag(cmd, "--jev-max-usd") == ["0.600000"]
        assert flag(cmd, "--jev-cache") == ["/data/jev/fusion-cache.jsonl"]

    def test_jev_matching_splits_forty_percent_evenly_across_the_chunks(self):
        cmd = stages.jev_match_cmd(settings(), JOB, 1, "acme_list", 3)
        assert [str(c) for c in cmd[:2]] == ["/opt/venvs/matching/bin/python", "/opt/matching/jev_match.py"]
        assert flag(cmd, "--chunk-dir") == [f"{JOB}/chunks/001"]
        assert flag(cmd, "--added-source") == ["acme_list"]
        assert flag(cmd, "--max-usd") == ["0.133333"]
        assert flag(cmd, "--cache") == [f"{JOB}/jev/matching-cache-001.jsonl"]
        assert flag(cmd, "--max-candidates") == ["5"]

    def test_the_budget_follows_the_setting_and_the_parts_never_add_up_past_it(self):
        cmd = stages.jev_match_cmd(settings(TM_JEV_MAX_USD_PER_RUN="0.50"), JOB, 0, "a", 7)
        per_chunk = float(flag(cmd, "--max-usd")[0])
        assert per_chunk * 7 <= 0.5 * stages.JEV_MATCHING_SHARE
        fuse = stages.fuse_cmd(settings(TM_JEV_MAX_USD_PER_RUN="0.50"), JOB, "r", "a", "jev")
        assert float(flag(fuse, "--jev-max-usd")[0]) + per_chunk * 7 <= 0.5

    def test_no_command_carries_the_key(self):
        s = settings()
        every = [
            stages.ingest_cmd(s, JOB),
            stages.match_cmd(s, JOB, 0),
            stages.jev_match_cmd(s, JOB, 0, "a", 1),
            stages.merge_cmd(s, JOB, 2, "a", True),
            stages.fuse_cmd(s, JOB, "r", "a", "jev"),
        ]
        assert not [c for cmd in every for c in cmd if "OPENROUTER" in str(c) or str(c).startswith("sk-")]


class TestExitCodes:
    @pytest.mark.parametrize(
        ("code", "expected"),
        [(3, "jev_budget_exceeded"), (4, "jev_unavailable"), (5, "jev_error"), (1, "matching_failed")],
    )
    def test_the_jev_commands_map_exits_3_4_and_5(self, code, expected):
        assert stages.failure_code(stages.JEV_MATCH, code) == expected

    def test_jev_fusion_maps_them_too_and_other_exits_are_fusion_failed(self):
        assert stages.failure_code(stages.FUSE_JEV, 3) == "jev_budget_exceeded"
        assert stages.failure_code(stages.FUSE_JEV, 2) == "fusion_failed"

    @pytest.mark.parametrize("stage", [stages.INGEST, stages.MATCH, stages.MERGE, stages.FUSE])
    def test_the_other_commands_never_read_3_4_or_5_as_jev(self, stage):
        assert {stages.failure_code(stage, c) for c in (3, 4, 5)} == {stage.failure_code}

    def test_each_stage_names_its_code_and_job_stage(self):
        assert [
            (s.failure_code, s.job_stage) for s in (stages.INGEST, stages.MATCH, stages.MERGE, stages.FUSE)
        ] == [
            ("ingestion_failed", "preparing"),
            ("matching_failed", "matching"),
            ("merge_failed", "merging"),
            ("fusion_failed", "fusing"),
        ]


def py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class TestRunStage:
    def test_a_good_run_logs_its_output(self, tmp_path):
        log = tmp_path / "logs" / "x.log"
        stages.run_stage(
            stages.MATCH, py("print('hello'); import sys; print('err', file=sys.stderr)"), {}, 20, log
        )
        text = log.read_text()
        assert "== matching" in text and "hello" in text and "err" in text

    def test_a_second_stage_adds_to_the_same_log(self, tmp_path):
        log = tmp_path / "x.log"
        stages.run_stage(stages.MATCH, py("print('one')"), {}, 20, log)
        stages.run_stage(stages.JEV_MATCH, py("print('two')"), {}, 20, log)
        assert (
            log.read_text().index("one")
            < log.read_text().index("== jev-match")
            < log.read_text().index("two")
        )

    def test_a_nonzero_exit_names_the_stage_code(self, tmp_path):
        with pytest.raises(StepFailed) as caught:
            stages.run_stage(stages.MERGE, py("import sys; sys.exit(2)"), {}, 20, tmp_path / "x.log")
        assert (caught.value.code, caught.value.stage) == ("merge_failed", "merging")

    def test_a_jev_exit_maps_to_its_code(self, tmp_path):
        with pytest.raises(StepFailed) as caught:
            stages.run_stage(stages.JEV_MATCH, py("import sys; sys.exit(3)"), {}, 20, tmp_path / "x.log")
        assert caught.value.code == "jev_budget_exceeded"

    def test_a_tool_that_cannot_start_is_a_stage_failure(self, tmp_path):
        with pytest.raises(StepFailed) as caught:
            stages.run_stage(stages.INGEST, ["/no/such/tool"], {}, 20, tmp_path / "x.log")
        assert caught.value.code == "ingestion_failed"

    def test_the_stage_gets_only_the_environment_it_is_given(self, tmp_path):
        log = tmp_path / "x.log"
        code = "import os; print(sorted(os.environ))"
        stages.run_stage(stages.MATCH, py(code), {"ONLY": "this"}, 20, log)
        assert "'ONLY'" in log.read_text() and "HOME" not in log.read_text()

    def test_the_log_keeps_the_start_and_the_end_past_its_cap(self, tmp_path, monkeypatch):
        monkeypatch.setattr(stages, "LOG_CAP_BYTES", 30_000)
        monkeypatch.setattr(stages, "LOG_TAIL_BYTES", 4_000)
        log = tmp_path / "x.log"
        code = "for i in range(20000): print('line', i, 'x' * 40)"
        stages.run_stage(stages.MATCH, py(code), {}, 60, log)
        text = log.read_text()
        assert len(text) < 30_000 + 200
        assert "line 0 " in text and "line 19999 " in text and "output cut" in text
        assert "line 10000 " not in text

    def test_a_step_that_used_its_budget_logs_only_the_end(self, tmp_path, monkeypatch):
        monkeypatch.setattr(stages, "LOG_CAP_BYTES", 2_000)
        monkeypatch.setattr(stages, "LOG_TAIL_BYTES", 500)
        log = tmp_path / "x.log"
        log.write_bytes(b"y" * 2_500)  # an earlier stage filled the log
        stages.run_stage(stages.MATCH, py("for i in range(300): print('z' * 20, i)"), {}, 60, log)
        assert len(log.read_bytes()) < 2_500 + 700


class TestDeadline:
    def test_it_is_the_rq_timeout_less_the_margin(self, monkeypatch):
        monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", 60)
        assert 2330 < stages.Deadline(2400).left() <= 2340

    def test_it_never_goes_below_a_moment(self, monkeypatch):
        monkeypatch.setattr(stages, "TIMEOUT_MARGIN_S", 60)
        assert stages.Deadline(10).left() > 0
