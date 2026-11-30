from datetime import UTC, datetime

import pytest

from fusion_engine.run_baseline import new_run_dir, parse_args, run_label


def test_tolerance_outside_the_list_is_refused():
    with pytest.raises(SystemExit):
        parse_args(["--tolerance", "0.03"])
    assert parse_args(["--tolerance", "0.02"]).tolerance == 0.02


def test_same_minute_runs_get_a_suffix(tmp_path):
    base = "20261019-1200_tuned_validation_gold"
    first, second, third = (new_run_dir(tmp_path, base) for _ in range(3))
    assert [p.name for p in (first, second, third)] == [base, f"{base}-2", f"{base}-3"]
    assert all(p.is_dir() for p in (first, second, third))


def test_run_label_tells_runs_apart():
    t = datetime(2026, 10, 19, 16, 54, tzinfo=UTC)
    assert (
        run_label("tuned", "gold", "x/membership.csv", t) == "Fusion tuned · gold clusters · 19 Oct 16:54 UTC"
    )
    label = run_label("tuned", "pipeline", "data/matching/v0_p1/membership.csv", t)
    assert label.startswith("Fusion tuned · v0_p1 clusters")
