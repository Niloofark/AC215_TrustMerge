"""Agreement-based confidence, accuracy-coverage curves, thresholds and bootstrap intervals.

Agreement confidence (share of value-providing sources that support the chosen value) is the MS2
confidence signal. It turns a rule baseline into a curve, so the MS3 calibrated model has to beat a fair
confidence baseline, not just one accuracy number.

Threshold rule (team guide, section 7): the lowest confidence threshold whose one-sided 95% upper
bound (Clopper-Pearson) on the error among accepted VALIDATION cells is <= the tolerance.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .config import CONFIDENCE_LEVEL, N_BOOT, SEED


def agreement_confidence(supporting: int, total: int) -> float:
    """Smoothed share of sources that agree with the chosen value: (agreeing + 1) / (sources + 2).

    Same formula as the app (containers/api, runs.py), so fusion's curves describe what reviewers see.
    One source alone gives 0.67 (never looks certain), two of two 0.75, three of three 0.80, one of two 0.50.
    Sources are counted, not records."""
    return 0.0 if total == 0 else (supporting + 1) / (total + 2)


def _binom_cdf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    lp, lq = math.log(p), math.log1p(-p)
    return min(
        1.0,
        sum(
            math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
            for i in range(0, k + 1)
        ),
    )


def error_upper_bound(errors: int, n: int, level: float = CONFIDENCE_LEVEL) -> float:
    """One-sided Clopper-Pearson upper bound on an error rate (errors out of n). n = 0 -> 1.0.
    Treats cells as independent; the record-level bootstrap in bootstrap_by_cluster is the robustness check."""
    if n == 0:
        return 1.0
    if errors >= n:
        return 1.0
    alpha = 1.0 - level
    lo, hi = errors / n, 1.0
    for _ in range(100):  # bisection on P(X <= errors | n, p) = alpha
        mid = (lo + hi) / 2
        if _binom_cdf(errors, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def accuracy_coverage_curve(
    df: pd.DataFrame, conf_col: str = "confidence", correct_col: str = "correct"
) -> pd.DataFrame:
    """Accept values in order of decreasing confidence; one row per distinct threshold.

    coverage = accepted / all graded cells (cells without confidence are never accepted);
    error_rate = point estimate among accepted; error_ucb = its one-sided 95% upper bound.
    Ties in confidence are accepted together (a threshold cannot split them).
    """
    n = len(df)
    d = df[[conf_col, correct_col]].dropna(subset=[conf_col])
    rows = []
    for thr in sorted(d[conf_col].unique(), reverse=True):
        acc = d[d[conf_col] >= thr]
        k, errors = len(acc), int((~acc[correct_col].astype(bool)).sum())
        rows.append(
            {
                "threshold": float(thr),
                "accepted": k,
                "coverage": k / n if n else 0.0,
                "accuracy": 1 - errors / k,
                "error_rate": errors / k,
                "error_ucb": error_upper_bound(errors, k),
            }
        )
    return pd.DataFrame(
        rows, columns=["threshold", "accepted", "coverage", "accuracy", "error_rate", "error_ucb"]
    )


def threshold_for_tolerance(curve: pd.DataFrame, tolerance: float, method: str = "ucb") -> dict:
    """Lowest threshold (= most automation) whose error (upper bound by default) <= tolerance.
    Choose on VALIDATION data; apply the same threshold unchanged to test data.
    A threshold of 0 or below is never chosen: confidence 0.0 means no support, and such values are never
    auto-accepted (decision.decide)."""
    col = {"ucb": "error_ucb", "point": "error_rate"}[method]
    ok = curve[(curve[col] <= tolerance) & (curve["threshold"] > 0)]
    if ok.empty:
        return {
            "tolerance": tolerance,
            "method": method,
            "threshold": None,
            "coverage": 0.0,
            "accepted": 0,
            "error_rate": None,
            "error_ucb": None,
        }
    best = ok.sort_values(["coverage", "threshold"], ascending=[False, False]).iloc[0]
    return {
        "tolerance": tolerance,
        "method": method,
        "threshold": float(best["threshold"]),
        "coverage": float(best["coverage"]),
        "accepted": int(best["accepted"]),
        "error_rate": float(best["error_rate"]),
        "error_ucb": float(best["error_ucb"]),
    }


def apply_threshold(
    df: pd.DataFrame, threshold: float | None, conf_col: str = "confidence", correct_col: str = "correct"
) -> dict:
    """Automation rate and accepted-value error at a fixed threshold (e.g. the validation threshold on test)."""
    if threshold is None or len(df) == 0:
        return {"automation_rate": 0.0, "accepted": 0, "error_rate": None}
    acc = df[df[conf_col] >= threshold]
    return {
        "automation_rate": len(acc) / len(df),
        "accepted": len(acc),
        "error_rate": float(1 - acc[correct_col].mean()) if len(acc) else None,
    }


def bootstrap_by_cluster(
    df: pd.DataFrame,
    stat,
    n_boot: int = N_BOOT,
    seed: int = SEED,
    cluster_col: str = "anchor_id",
    level: float = 0.95,
) -> tuple[float, float]:
    """Percentile interval for stat(df), resampling whole gold records (clusters), not single values."""
    rng = np.random.default_rng(seed)
    groups = {k: g for k, g in df.groupby(cluster_col)}
    keys = list(groups)
    values = []
    for _ in range(n_boot):
        sample = rng.choice(len(keys), size=len(keys), replace=True)
        v = stat(pd.concat([groups[keys[i]] for i in sample], ignore_index=True))
        if v is not None and not (isinstance(v, float) and np.isnan(v)):
            values.append(v)
    if not values:
        return (float("nan"), float("nan"))
    a = (1 - level) / 2
    return float(np.percentile(values, 100 * a)), float(np.percentile(values, 100 * (1 - a)))


def bootstrap_ratio(
    df: pd.DataFrame,
    numerator: pd.Series,
    denominator: pd.Series,
    n_boot: int = N_BOOT,
    seed: int = SEED,
    cluster_col: str = "anchor_id",
    level: float = 0.95,
) -> tuple[float, float]:
    """Fast record-level bootstrap for ratio statistics sum(numerator) / sum(denominator)
    (accuracy, coverage, error among accepted). Same resampling as bootstrap_by_cluster."""
    g = (
        pd.DataFrame(
            {
                "c": df[cluster_col].values,
                "n": numerator.astype(float).values,
                "d": denominator.astype(float).values,
            }
        )
        .groupby("c")[["n", "d"]]
        .sum()
    )
    num, den = g["n"].to_numpy(), g["d"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(g), size=(n_boot, len(g)))
    tot_n, tot_d = num[idx].sum(axis=1), den[idx].sum(axis=1)
    ratios = tot_n[tot_d > 0] / tot_d[tot_d > 0]
    if ratios.size == 0:
        return (float("nan"), float("nan"))
    a = (1 - level) / 2
    return float(np.percentile(ratios, 100 * a)), float(np.percentile(ratios, 100 * (1 - a)))


def unanimous_share(cells: pd.DataFrame) -> dict:
    """Share of graded cells whose candidates all agree (one distinct value from >= 2 sources), and their accuracy."""
    u = (cells["n_values"] == 1) & (cells["n_sources"] >= 2)
    return {
        "share": float(u.mean()) if len(cells) else 0.0,
        "accuracy": float(cells.loc[u, "correct"].mean()) if u.any() else None,
        "n": int(u.sum()),
    }
