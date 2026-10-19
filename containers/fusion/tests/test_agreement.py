import pandas as pd
import pytest

from fusion_engine.agreement import (accuracy_coverage_curve, apply_threshold, bootstrap_ratio,
                                     error_upper_bound, threshold_for_tolerance)


def test_upper_bound_rule_of_three():
    # zero errors: the one-sided 95% bound is about 3/n
    assert error_upper_bound(0, 300) == pytest.approx(0.00994, abs=2e-4)
    assert error_upper_bound(0, 100) == pytest.approx(0.0295, abs=5e-4)
    assert error_upper_bound(5, 5) == 1.0 and error_upper_bound(0, 0) == 1.0


def test_curve_and_thresholds():
    df = pd.DataFrame({"anchor_id": list("abcde"),
                       "confidence": [1.0, 1.0, 0.67, 0.5, 0.5],
                       "correct": [True, True, True, False, True]})
    curve = accuracy_coverage_curve(df)
    assert list(curve["accepted"]) == [2, 3, 5]
    point = threshold_for_tolerance(curve, 0.0, "point")
    assert point["threshold"] == 0.67 and point["coverage"] == pytest.approx(0.6)
    # 3 accepted, 0 errors: the upper bound (~0.63) is far above 5% -> no threshold
    assert threshold_for_tolerance(curve, 0.05, "ucb")["threshold"] is None
    assert apply_threshold(df, 0.67)["automation_rate"] == pytest.approx(0.6)


def test_bootstrap_ratio_is_record_level_and_reproducible():
    df = pd.DataFrame({"anchor_id": ["a", "a", "b", "b", "c", "c"],
                       "correct": [True, True, False, False, True, False]})
    ones = pd.Series(1.0, index=df.index)
    ci1 = bootstrap_ratio(df, df["correct"], ones, n_boot=500)
    ci2 = bootstrap_ratio(df, df["correct"], ones, n_boot=500)
    assert ci1 == ci2 and 0.0 <= ci1[0] <= 0.5 <= ci1[1] <= 1.0


def test_confidence_matches_the_app_formula():
    from fusion_engine.agreement import agreement_confidence
    # the app's documented values (containers/api/README.md)
    assert round(agreement_confidence(1, 1), 2) == 0.67
    assert agreement_confidence(2, 2) == 0.75
    assert agreement_confidence(3, 3) == 0.8
    assert agreement_confidence(1, 2) == 0.5
