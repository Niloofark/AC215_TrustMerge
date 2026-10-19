import pytest

from fusion_engine.run_baseline import new_run_dir, parse_args


def test_tolerance_outside_the_list_is_refused():
    with pytest.raises(SystemExit):
        parse_args(["--tolerance", "0.03"])
    assert parse_args(["--tolerance", "0.02"]).tolerance == 0.02


def test_same_minute_runs_get_a_suffix(tmp_path):
    base = "20261019-1200_tuned_validation_gold"
    first, second, third = (new_run_dir(tmp_path, base) for _ in range(3))
    assert [p.name for p in (first, second, third)] == [base, f"{base}-2", f"{base}-3"]
    assert all(p.is_dir() for p in (first, second, third))
