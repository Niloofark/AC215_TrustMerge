"""Settings: defaults, allowed ranges, command arrays and the test hooks."""

import json
from pathlib import Path

import pytest

from tm_worker.settings import load_settings


def test_defaults():
    s = load_settings({})
    assert s.redis_url == "redis://localhost:6379/0"
    assert (s.jobs_dir, s.app_runs_dir, s.runs_dir) == (
        Path("/data/jobs"),
        Path("/data/app_runs"),
        Path("/data/runs"),
    )
    assert s.model_store == Path("/data/matching-models")
    assert s.bench == Path("/data/raw/madi")
    assert s.bench_input == Path("/data/raw/madi/use cases/companies/base/input")
    assert s.schema_path == s.bench_input / "schemamatching" / "target_schema.json"
    assert s.baseline_data_dir == s.bench_input / "data"
    assert s.baseline_mapping == Path("/data/normalized/schema_mapping.csv")
    assert s.frozen_tuned_run == Path("/opt/tm_worker/frozen/tuned_validation")
    assert s.calibrated_model_dir == Path("/data/models/20261111-051511_tuned_validation_pipeline__logreg")
    assert s.chunk_rows == 2000
    assert (s.jev_enabled, s.jev_max_usd_per_run) == (False, 1.0)
    assert (s.timeout_prepare_s, s.timeout_chunk_s, s.timeout_reduce_s) == (1200, 2400, 2400)


def test_stage_commands_default_to_the_venvs_in_the_image():
    s = load_settings({})
    assert s.ingestion_cmd == ("/opt/venvs/ingestion/bin/python", "/opt/ingestion/cli.py")
    assert s.matching_cmd == ("/opt/venvs/matching/bin/python", "/opt/matching/cli.py")
    assert s.jev_match_cmd == ("/opt/venvs/matching/bin/python", "/opt/matching/jev_match.py")
    assert s.fusion_cmd == ("/opt/venvs/fusion/bin/fusion-run",)


def test_values_come_from_the_environment():
    s = load_settings(
        {
            "TM_REDIS_URL": "redis://redis:6379/0",
            "TM_JOBS_DIR": "/e2e/jobs",
            "TM_APP_RUNS_DIR": "/e2e/app_runs",
            "TM_RUNS_DIR": "/e2e/runs",
            "TM_MODEL_STORE": "/e2e/models",
            "TM_BENCH": "/bench",
            "TM_BASELINE_DATA_DIR": "/fixtures/baseline_small/data",
            "TM_BASELINE_MAPPING": "/fixtures/baseline_small/schema_mapping.csv",
            "TM_FROZEN_TUNED_RUN": "/frozen",
            "TM_CALIBRATED_MODEL_DIR": "/models/logreg",
            "TM_CHUNK_ROWS": "500",
            "TM_JEV_ENABLED": "true",
            "TM_JEV_MAX_USD_PER_RUN": "0.25",
            "TM_TIMEOUT_PREPARE_S": "61",
            "TM_TIMEOUT_CHUNK_S": "62",
            "TM_TIMEOUT_REDUCE_S": "63",
        }
    )
    assert s.redis_url == "redis://redis:6379/0"
    assert (s.jobs_dir, s.app_runs_dir, s.runs_dir) == (
        Path("/e2e/jobs"),
        Path("/e2e/app_runs"),
        Path("/e2e/runs"),
    )
    assert s.model_store == Path("/e2e/models")
    assert s.bench_input == Path("/bench/use cases/companies/base/input")
    assert s.baseline_data_dir == Path("/fixtures/baseline_small/data")
    assert s.baseline_mapping == Path("/fixtures/baseline_small/schema_mapping.csv")
    assert (s.frozen_tuned_run, s.calibrated_model_dir) == (Path("/frozen"), Path("/models/logreg"))
    assert s.chunk_rows == 500
    assert (s.jev_enabled, s.jev_max_usd_per_run) == (True, 0.25)
    assert (s.timeout_prepare_s, s.timeout_chunk_s, s.timeout_reduce_s) == (61, 62, 63)


def test_the_baseline_data_dir_follows_tm_bench():
    s = load_settings({"TM_BENCH": "/elsewhere"})
    assert s.baseline_data_dir == Path("/elsewhere/use cases/companies/base/input/data")


@pytest.mark.parametrize(
    ("value", "ok"), [("199", False), ("200", True), ("2000", True), ("20000", True), ("20001", False)]
)
def test_chunk_rows_stay_between_200_and_20000(value, ok):
    if ok:
        assert load_settings({"TM_CHUNK_ROWS": value}).chunk_rows == int(value)
    else:
        with pytest.raises(ValueError, match="TM_CHUNK_ROWS"):
            load_settings({"TM_CHUNK_ROWS": value})


@pytest.mark.parametrize("value", ["abc", "-5", "1.5", "0"])
def test_chunk_rows_must_be_a_whole_number(value):
    with pytest.raises(ValueError, match="TM_CHUNK_ROWS"):
        load_settings({"TM_CHUNK_ROWS": value})


@pytest.mark.parametrize("name", ["TM_TIMEOUT_PREPARE_S", "TM_TIMEOUT_CHUNK_S", "TM_TIMEOUT_REDUCE_S"])
@pytest.mark.parametrize("value", ["0", "-1", "soon"])
def test_timeouts_must_be_positive_whole_seconds(name, value):
    with pytest.raises(ValueError, match=name):
        load_settings({name: value})


@pytest.mark.parametrize("value", ["0", "-1", "lots", "nan", "inf"])
def test_the_jev_budget_must_be_a_positive_number(value):
    with pytest.raises(ValueError, match="TM_JEV_MAX_USD_PER_RUN"):
        load_settings({"TM_JEV_MAX_USD_PER_RUN": value})


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("ON", True), ("0", False), ("no", False), ("", False)],
)
def test_jev_is_off_unless_asked_for(value, expected):
    assert load_settings({"TM_JEV_ENABLED": value}).jev_enabled is expected


def test_a_command_is_split_into_an_argument_array():
    s = load_settings({"TM_INGESTION_CMD": "python3 '/tmp/my stage.py' --fast"})
    assert s.ingestion_cmd == ("python3", "/tmp/my stage.py", "--fast")


def test_a_blank_command_means_the_default():
    assert load_settings({"TM_FUSION_CMD": "   "}).fusion_cmd == ("/opt/venvs/fusion/bin/fusion-run",)


def test_an_unclosed_quote_in_a_command_is_refused():
    with pytest.raises(ValueError):
        load_settings({"TM_MATCHING_CMD": "python 'oops"})


HOOKS = {"TM_TEST_SLOW_SOURCE": "slow_me", "TM_TEST_DELAY_S": "15", "TM_TEST_FAIL_ONCE_SOURCE": "fail_once"}


def test_test_hooks_are_ignored_without_tm_test_hooks():
    s = load_settings(HOOKS)
    assert (s.test_hooks, s.test_slow_source, s.test_delay_s, s.test_fail_once_source) == (
        False,
        None,
        0.0,
        None,
    )


@pytest.mark.parametrize("flag", ["true", "yes", "0", ""])
def test_only_tm_test_hooks_1_turns_the_hooks_on(flag):
    assert load_settings({**HOOKS, "TM_TEST_HOOKS": flag}).test_hooks is False
    assert load_settings({**HOOKS, "TM_TEST_HOOKS": flag}).test_slow_source is None


def test_test_hooks_are_read_with_tm_test_hooks_1():
    s = load_settings({**HOOKS, "TM_TEST_HOOKS": "1"})
    assert (s.test_hooks, s.test_slow_source, s.test_delay_s, s.test_fail_once_source) == (
        True,
        "slow_me",
        15.0,
        "fail_once",
    )


def test_a_bad_hook_delay_is_refused_only_when_the_hooks_are_on():
    assert load_settings({"TM_TEST_DELAY_S": "soon"}).test_delay_s == 0.0
    with pytest.raises(ValueError, match="TM_TEST_DELAY_S"):
        load_settings({"TM_TEST_HOOKS": "1", "TM_TEST_DELAY_S": "soon"})


def test_the_redis_url_stays_out_of_the_repr():
    s = load_settings({"TM_REDIS_URL": "redis://:s3cret-pass@redis:6379/0"})
    assert "s3cret-pass" not in repr(s)
    assert s.redis_url.endswith("@redis:6379/0")


def test_the_process_environment_is_the_default(monkeypatch):
    monkeypatch.setenv("TM_CHUNK_ROWS", "300")
    assert load_settings().chunk_rows == 300


def test_recovery_timing_override_requires_test_hooks():
    config = {"TM_TEST_RECOVERY_TTL_S": "9"}
    assert load_settings(config).test_recovery_ttl_s is None
    assert load_settings({"TM_TEST_HOOKS": "1"}).test_recovery_ttl_s is None
    assert load_settings({**config, "TM_TEST_HOOKS": "1"}).test_recovery_ttl_s == 9
    with pytest.raises(ValueError, match="TM_TEST_RECOVERY_TTL_S"):
        load_settings({"TM_TEST_HOOKS": "1", "TM_TEST_RECOVERY_TTL_S": "1"})


def test_the_model_current_json_names_is_used_when_it_is_on_the_share(tmp_path):
    from tm_worker.settings import default_calibrated_model

    pointer, pinned = tmp_path / "current.json", tmp_path / "pinned"
    assert default_calibrated_model(pointer, pinned) == pinned  # nothing promoted yet
    pointer.write_text(json.dumps({"model": "new"}))
    assert default_calibrated_model(pointer, pinned) == pinned  # the folder is not on the share
    (tmp_path / "new").mkdir()
    assert default_calibrated_model(pointer, pinned) == pinned  # not a model folder
    (tmp_path / "new" / "model.json").write_text("{}")
    assert default_calibrated_model(pointer, pinned) == tmp_path / "new"


@pytest.mark.parametrize(
    "text", ["not json", "[]", '{"model": "../elsewhere"}', '{"model": ""}', '{"model": 3}']
)
def test_a_pointer_it_cannot_use_falls_back_to_the_pinned_model(tmp_path, text):
    from tm_worker.settings import default_calibrated_model

    pointer = tmp_path / "models" / "current.json"
    pointer.parent.mkdir()
    pointer.write_text(text)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "model.json").write_text("{}")
    assert default_calibrated_model(pointer, tmp_path / "pinned") == tmp_path / "pinned"


def test_tm_calibrated_model_dir_overrides_the_promoted_model(tmp_path, monkeypatch):
    import tm_worker.settings as settings

    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "model.json").write_text("{}")
    (tmp_path / "current.json").write_text(json.dumps({"model": "m"}))
    monkeypatch.setattr(settings, "CURRENT_CALIBRATED_POINTER", str(tmp_path / "current.json"))
    assert load_settings({}).calibrated_model_dir == tmp_path / "m"
    assert load_settings({"TM_CALIBRATED_MODEL_DIR": "/models/x"}).calibrated_model_dir == Path("/models/x")
