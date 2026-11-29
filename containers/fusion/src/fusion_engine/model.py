"""Calibrated confidence model (MS3): P(candidate value is correct) from the features table.

Steps (docs/plan.md section 7):
1. Source reliability: how often each source was right for each attribute, smoothed toward the overall rate.
   Always computed on OTHER companies than the one being scored (out-of-fold), so no company grades itself.
2. Base model: L2 logistic regression on the clues of features.py, plus one-hot source, attribute and
   source x attribute. A shallow gradient-boosting model is available as an ablation only.
3. Platt calibration: a one-feature logistic regression on the base model's score, so that values given 0.9
   are right about 90% of the time. Isotonic calibration needs more data than 100 validation companies.

Every split is by company (cluster_id): a company is never in the training and the scored part at once.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import SEED
from .features import CATEGORICAL_FEATURES, FEATURE_COLUMNS

KINDS = ("logreg", "gbm")
C_GRID = (0.01, 0.1, 1.0, 10.0)  # L2 strength tried by inner cross-validation (logistic regression)
RELIABILITY_PRIOR = 5.0  # pseudo-counts pulling a source's rate toward the overall rate
N_FOLDS = 5
INNER_FOLDS = 3
CATEGORICAL = ["source", "attribute", "source_attribute", *CATEGORICAL_FEATURES]
# Not used by the model: recency_gap_days. The three sources have fixed dates five months apart, so the clue mostly
# encodes which sources cover the cell (FullContact is the newest), and its weight read as "older data is better".
# source_set states the same thing directly (validation: same calibration, ECE 0.025). It stays in features.csv.
DROPPED = ("recency_gap_days",)
NUMERIC = [c for c in FEATURE_COLUMNS if c not in (*DROPPED, "cluster_size")] + [
    "log_cluster_size",
    "source_reliability",
]
EPS = 1e-6


# ---------------------------------------------------------------- folds and reliability


def company_folds(groups: pd.Series, k: int = N_FOLDS, seed: int = SEED) -> np.ndarray:
    """Fold number (0..k-1) per row; all rows of a company (cluster_id) share one fold."""
    companies = np.array(sorted(groups.astype(str).unique()))
    rng = np.random.default_rng(seed)
    rng.shuffle(companies)
    fold_of = {c: i % k for i, c in enumerate(companies)}
    return groups.astype(str).map(fold_of).to_numpy()


def reliability_table(train: pd.DataFrame, prior_strength: float = RELIABILITY_PRIOR) -> tuple[dict, float]:
    """(source, attribute) -> smoothed share of correct candidates, and the overall share (for unseen pairs)."""
    overall = float(train["label"].mean()) if len(train) else 0.5
    stats = train.groupby(["source", "attribute"])["label"].agg(["sum", "count"])
    table = {
        k: float((r["sum"] + prior_strength * overall) / (r["count"] + prior_strength))
        for k, r in stats.iterrows()
    }
    return table, overall


def apply_reliability(df: pd.DataFrame, table: dict, overall: float) -> pd.Series:
    return pd.Series(
        [table.get((s, a), overall) for s, a in zip(df["source"], df["attribute"], strict=False)],
        index=df.index,
        dtype=float,
    )


def oof_reliability(df: pd.DataFrame, k: int = INNER_FOLDS, seed: int = SEED) -> pd.Series:
    """Reliability for each row computed on the other companies only (used for training rows)."""
    folds = company_folds(df["cluster_id"], k, seed)
    out = pd.Series(np.nan, index=df.index, dtype=float)
    for f in range(k):
        held = folds == f
        table, overall = reliability_table(df[~held])
        out[held] = apply_reliability(df[held], table, overall)
    return out


# ---------------------------------------------------------------- design matrix


def design(df: pd.DataFrame, reliability: pd.Series) -> pd.DataFrame:
    """Model inputs: the numeric clues (two rescaled) and the categorical ones."""
    x = df[[c for c in FEATURE_COLUMNS if c in df.columns]].astype(float).copy()
    x["log_cluster_size"] = np.log1p(x.pop("cluster_size"))
    x["source_reliability"] = reliability.to_numpy()
    x["source"] = df["source"].astype(str).to_numpy()
    x["attribute"] = df["attribute"].astype(str).to_numpy()
    x["source_attribute"] = x["source"] + "|" + x["attribute"]
    for col in CATEGORICAL_FEATURES:
        x[col] = df[col].astype(str).to_numpy()
    return x[NUMERIC + CATEGORICAL]


def base_estimator(kind: str, c: float = 1.0, seed: int = SEED) -> Pipeline:
    if kind == "logreg":
        prep = ColumnTransformer(
            [("num", StandardScaler(), NUMERIC), ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL)]
        )
        clf = LogisticRegression(C=c, max_iter=5000)
    elif kind == "gbm":
        prep = ColumnTransformer(
            [
                ("num", "passthrough", NUMERIC),
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL),
            ]
        )
        clf = HistGradientBoostingClassifier(
            max_depth=3,
            learning_rate=0.05,
            max_iter=200,
            min_samples_leaf=20,
            l2_regularization=1.0,
            random_state=seed,
        )
    else:
        raise ValueError(f"unknown model kind {kind!r}; choose from {KINDS}")
    return Pipeline([("prep", prep), ("clf", clf)])


def raw_score(est: Pipeline, x: pd.DataFrame) -> np.ndarray:
    """Uncalibrated score on the logit scale (the input of Platt calibration)."""
    clf = est.named_steps["clf"]
    if hasattr(clf, "decision_function") and isinstance(clf, LogisticRegression):
        return est.decision_function(x)
    p = np.clip(est.predict_proba(x)[:, 1], EPS, 1 - EPS)
    return np.log(p / (1 - p))


# ---------------------------------------------------------------- the model


@dataclass
class ConfidenceModel:
    """Base model + source reliability + Platt calibration, fitted on labelled candidates."""

    kind: str = "logreg"
    seed: int = SEED
    c: float | None = None  # chosen by inner cross-validation when None (logreg only)
    reliability: dict = field(default_factory=dict)
    reliability_overall: float = 0.5
    platt: tuple[float, float] = (1.0, 0.0)  # p = sigmoid(a * raw + b)
    estimator: Pipeline | None = None
    c_scores: dict = field(default_factory=dict)

    def fit(self, train: pd.DataFrame, oof_raw: np.ndarray | None = None) -> ConfidenceModel:
        """Fit on labelled rows. Platt is fitted on `oof_raw` (out-of-fold scores of the same rows) when given,
        otherwise on inner out-of-fold scores."""
        train = _labelled(train)
        y = train["label"].astype(int).to_numpy()
        rel_train = oof_reliability(train, seed=self.seed)
        x = design(train, rel_train)
        if self.kind == "logreg" and self.c is None:
            self.c, self.c_scores = choose_c(train, seed=self.seed)
        self.estimator = base_estimator(self.kind, self.c or 1.0, self.seed).fit(x, y)
        self.reliability, self.reliability_overall = reliability_table(train)
        if oof_raw is None:
            oof_raw = inner_oof_raw(train, self.kind, self.c or 1.0, self.seed)
        self.platt = fit_platt(oof_raw, y)
        return self

    def raw(self, df: pd.DataFrame) -> np.ndarray:
        rel = apply_reliability(df, self.reliability, self.reliability_overall)
        return raw_score(self.estimator, design(df, rel))

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        """Calibrated P(correct) for each candidate row (labels are not needed)."""
        return platt_apply(self.raw(df), self.platt)

    def coefficients(self) -> pd.Series:
        """Logistic-regression weights by input name (on standardized numeric clues), largest first."""
        if self.kind != "logreg" or self.estimator is None:
            return pd.Series(dtype=float)
        names = self.estimator.named_steps["prep"].get_feature_names_out()
        coefs = self.estimator.named_steps["clf"].coef_[0]
        return pd.Series(coefs, index=[n.split("__", 1)[1] for n in names]).sort_values(
            key=abs, ascending=False
        )


def _labelled(df: pd.DataFrame) -> pd.DataFrame:
    out = df[df["label"].notna()].copy()
    out["label"] = out["label"].astype(int)
    return out


def inner_oof_raw(train: pd.DataFrame, kind: str, c: float, seed: int, k: int = INNER_FOLDS) -> np.ndarray:
    """Out-of-fold raw scores on the training rows (each company scored by a model that did not see it)."""
    folds = company_folds(train["cluster_id"], k, seed)
    raw = np.zeros(len(train))
    for f in range(k):
        held = folds == f
        part = train[~held]
        est = base_estimator(kind, c, seed).fit(design(part, oof_reliability(part, seed=seed)), part["label"])
        table, overall = reliability_table(part)
        raw[held] = raw_score(est, design(train[held], apply_reliability(train[held], table, overall)))
    return raw


def choose_c(train: pd.DataFrame, grid=C_GRID, seed: int = SEED) -> tuple[float, dict]:
    """L2 strength with the lowest inner out-of-fold log loss (after Platt), by company folds."""
    y = train["label"].to_numpy()
    scores = {}
    for c in grid:
        raw = inner_oof_raw(train, "logreg", c, seed)
        scores[c] = float(log_loss(y, platt_apply(raw, fit_platt(raw, y)), labels=[0, 1]))
    return min(scores, key=scores.get), scores


def fit_platt(raw: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    lr = LogisticRegression(C=1e6, max_iter=1000).fit(np.asarray(raw).reshape(-1, 1), y)
    return float(lr.coef_[0][0]), float(lr.intercept_[0])


def platt_apply(raw: np.ndarray, platt: tuple[float, float]) -> np.ndarray:
    a, b = platt
    return 1.0 / (1.0 + np.exp(-(a * np.asarray(raw, dtype=float) + b)))


# ---------------------------------------------------------------- honest (out-of-fold) predictions


def cross_validate(
    df: pd.DataFrame, kind: str = "logreg", k: int = N_FOLDS, seed: int = SEED
) -> pd.DataFrame:
    """Out-of-fold predictions for every labelled candidate, split by company.

    For each fold, a model trained on the other folds (with its own C choice and reliability) gives raw scores;
    Platt calibration for a fold is then fitted on the raw scores of the OTHER folds (cross-fitted), so no
    calibrated probability has seen its own label. Columns added: fold, raw, p_uncalibrated, p_correct."""
    data = _labelled(df)
    folds = company_folds(data["cluster_id"], k, seed)
    raw = np.zeros(len(data))
    for f in range(k):
        held = folds == f
        m = ConfidenceModel(kind=kind, seed=seed).fit(data[~held])
        raw[held] = m.raw(data[held])
    p = np.zeros(len(data))
    y = data["label"].to_numpy()
    for f in range(k):
        held = folds == f
        p[held] = platt_apply(raw[held], fit_platt(raw[~held], y[~held]))
    out = data.assign(fold=folds, raw=raw, p_uncalibrated=1 / (1 + np.exp(-raw)), p_correct=p)
    return out


# ---------------------------------------------------------------- calibration checks


def expected_calibration_error(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    """Average gap between predicted and actual correctness over equal-width bins, weighted by bin size."""
    table = reliability_bins(p, y, bins)
    return float(
        (table["count"] * (table["mean_predicted"] - table["fraction_correct"]).abs()).sum() / max(len(p), 1)
    )


def reliability_bins(p: np.ndarray, y: np.ndarray, bins: int = 10) -> pd.DataFrame:
    """Rows of the reliability diagram: per bin, mean predicted probability and actual share correct."""
    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=float)
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    rows = []
    for b in range(bins):
        sel = idx == b
        if sel.any():
            rows.append(
                {
                    "bin_low": edges[b],
                    "bin_high": edges[b + 1],
                    "count": int(sel.sum()),
                    "mean_predicted": float(p[sel].mean()),
                    "fraction_correct": float(y[sel].mean()),
                }
            )
    return pd.DataFrame(rows, columns=["bin_low", "bin_high", "count", "mean_predicted", "fraction_correct"])


def probability_scores(p: np.ndarray, y: np.ndarray) -> dict:
    p = np.clip(np.asarray(p, dtype=float), EPS, 1 - EPS)
    return {
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "brier": float(brier_score_loss(y, p)),
        "ece": expected_calibration_error(p, y),
        "n": len(y),
        "share_correct": float(np.mean(y)),
    }


def load(model_dir: str | Path) -> tuple[ConfidenceModel, dict]:
    """A model folder written by fusion-train: the fitted model and its model.json (thresholds, version)."""
    model_dir = Path(model_dir)
    if not (model_dir / "model.joblib").is_file():
        raise FileNotFoundError(f"no model.joblib in {model_dir}: train one with fusion-train")
    meta = json.loads((model_dir / "model.json").read_text(encoding="utf-8"))
    return joblib.load(model_dir / "model.joblib"), meta
