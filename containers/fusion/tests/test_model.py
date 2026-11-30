"""Calibrated confidence model (fusion_engine.model, fusion_engine.train) on small synthetic data."""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from fusion_engine.features import FEATURE_COLUMNS
from fusion_engine.model import (
    ConfidenceModel,
    company_folds,
    cross_validate,
    expected_calibration_error,
    oof_reliability,
    reliability_bins,
    reliability_table,
)
from fusion_engine.train import choose_per_cell, chosen_confidence, schema_source, train

BENCH = Path(__file__).resolve().parents[3] / "data" / "raw" / "madi"  # tracked in Git

SOURCES = ["forbes", "dbpedia", "fullcontact"]
ATTRS = ["name", "city", "founded"]


def synthetic(n_companies=60, seed=0):
    """Candidates whose correctness mostly follows agreement, with forbes better than the others."""
    rng = np.random.default_rng(seed)
    rows = []
    for c in range(n_companies):
        for a in ATTRS:
            agree = rng.integers(1, 4)
            for s in SOURCES:
                row = {col: 0 for col in FEATURE_COLUMNS}
                row.update(
                    {
                        "cluster_id": f"c{c:03d}",
                        "attribute": a,
                        "record_id": f"{s}_{c}",
                        "source": s,
                        "value": f"v{c}{a}{s}",
                        "graded": 1,
                        "n_sources": 3,
                        "n_records": 3,
                        "n_agree_sources": int(agree),
                        "agree_share": agree / 3,
                        "unanimous": int(agree == 3),
                        "valid": 1,
                        "match_prob": 1.0,
                        "match_prob_min": 1.0,
                        "match_prob_mean": 1.0,
                        "cluster_size": 3,
                        "cluster_n_sources": 3,
                        "source_set": "dbpedia+forbes+fullcontact",
                    }
                )
                logit = -2.0 + 1.8 * agree + (1.0 if s == "forbes" else 0.0)
                row["label"] = int(rng.random() < 1 / (1 + np.exp(-logit)))
                rows.append(row)
    return pd.DataFrame(rows)


def test_company_folds_keep_a_company_together():
    df = synthetic(20)
    folds = company_folds(df["cluster_id"], 5, seed=0)
    per_company = pd.Series(folds).groupby(df["cluster_id"].to_numpy()).nunique()
    assert (per_company == 1).all()
    assert sorted(set(folds)) == [0, 1, 2, 3, 4]
    assert (company_folds(df["cluster_id"], 5, seed=0) == folds).all()  # deterministic


def test_reliability_is_smoothed_toward_the_overall_rate():
    train = pd.DataFrame(
        {"source": ["forbes"] * 2 + ["dbpedia"] * 2, "attribute": ["city"] * 4, "label": [1, 1, 0, 0]}
    )
    table, overall = reliability_table(train, prior_strength=2.0)
    assert overall == 0.5
    assert table[("forbes", "city")] == pytest.approx((2 + 2 * 0.5) / (2 + 2))
    assert table[("dbpedia", "city")] == pytest.approx((0 + 2 * 0.5) / (2 + 2))


def test_reliability_never_uses_the_scored_company():
    df = synthetic(30)
    df["label"] = 1
    df.loc[df["cluster_id"] == "c000", "label"] = 0  # one company where every value is wrong
    rel = oof_reliability(df, k=3, seed=0)
    # c000's own zeros are not in its reliability, so it still looks reliable
    assert rel[df["cluster_id"] == "c000"].min() > 0.9


def test_cross_validation_is_honest_and_informative():
    df = synthetic(60)
    oof = cross_validate(df, "logreg", k=5, seed=0)
    assert len(oof) == len(df) and oof["p_correct"].between(0, 1).all()
    assert (oof.groupby("cluster_id")["fold"].nunique() == 1).all()
    high, low = oof[oof["n_agree_sources"] == 3], oof[oof["n_agree_sources"] == 1]
    assert high["p_correct"].mean() > low["p_correct"].mean() + 0.3
    assert expected_calibration_error(oof["p_correct"].to_numpy(), oof["label"].to_numpy()) < 0.1


def test_model_predicts_without_labels_and_survives_saving(tmp_path):
    df = synthetic(40)
    model = ConfidenceModel(kind="logreg", seed=0).fit(df)
    unlabelled = df.drop(columns=["label"]).head(5)
    p = model.predict(unlabelled)
    assert p.shape == (5,) and ((p > 0) & (p < 1)).all()
    joblib.dump(model, tmp_path / "m.joblib")
    assert np.allclose(joblib.load(tmp_path / "m.joblib").predict(unlabelled), p)
    assert model.c in (0.01, 0.1, 1.0, 10.0)
    assert model.coefficients().index[0]  # named weights for the README and the TF


def test_gbm_ablation_runs():
    oof = cross_validate(synthetic(40), "gbm", k=4, seed=0)
    assert oof["p_correct"].between(0, 1).all()


def test_unknown_model_kind_is_refused():
    with pytest.raises(ValueError):
        ConfidenceModel(kind="forest").fit(synthetic(10))


def test_ece_and_reliability_bins():
    p = np.array([0.1, 0.1, 0.9, 0.9])
    assert expected_calibration_error(p, np.array([0, 0, 1, 1])) == pytest.approx(0.1)
    bins = reliability_bins(p, np.array([0, 1, 1, 1]))
    assert bins["count"].tolist() == [2, 2] and bins["fraction_correct"].tolist() == [0.5, 1.0]


def test_choose_per_cell_takes_the_most_likely_candidate():
    oof = pd.DataFrame(
        {
            "cluster_id": ["c1", "c1", "c2"],
            "attribute": ["city"] * 3,
            "source": SOURCES,
            "value": ["Berlin", "Wolfsburg", "Paris"],
            "p_correct": [0.2, 0.9, 0.5],
            "label": [0, 1, 1],
            "valid": [1, 1, 1],
        }
    )
    best = choose_per_cell(oof).set_index("cluster_id")
    assert best.loc["c1", "chosen_value_calibrated"] == "Wolfsburg"
    assert best.loc["c1", "confidence_calibrated"] == 0.9


def write_run(folder, split="validation"):
    df = synthetic(120)
    # clear-cut labels (agreement decides), so a 5% bound is reachable and a positive threshold gets frozen;
    # founded values are not dates, so no candidate "agrees" with them: they score 0.0 (no support)
    df["label"] = (df["n_agree_sources"] >= 2).astype(int)
    folder.mkdir()
    df.to_csv(folder / "features.csv", index=False)
    # the rules "chose" the Forbes candidate of each cell, so the model's confidence is a real candidate score
    cells = df[df["source"] == "forbes"][["cluster_id", "attribute", "value", "label"]].copy()
    cells = cells.rename(columns={"value": "chosen_value", "label": "correct"})
    cells["correct"] = cells["correct"].astype(bool)
    cells["anchor_id"] = cells["cluster_id"]
    cells["confidence"] = 0.75
    cells.to_csv(folder / "cells.csv", index=False)
    (folder / "run.json").write_text(json.dumps({"split": split, "clusters": "gold"}))
    (folder / "tuned_rules.json").write_text('{"rules": {}}')
    (folder / "manifest.json").write_text(json.dumps({"gold_version": "v2"}))
    return folder


def test_train_writes_the_model_folder(tmp_path):
    run = write_run(tmp_path / "run")
    metrics = train(run, kind="logreg", folds=4, n_boot=50)
    out = run / "model"
    for name in [
        "model.joblib",
        "model.json",
        "metrics.json",
        "oof_candidates.csv",
        "oof_cells.csv",
        "curve.csv",
        "reliability.csv",
        "coefficients.csv",
    ]:
        assert (out / name).is_file(), name
    meta = json.loads((out / "model.json").read_text())
    assert meta["split"] == "validation" and meta["tolerance"] == 0.05 and meta["gold_version"] == "v2"
    assert metrics["gold_version"] == "v2"  # reported next to every number
    frozen = [t for t in meta["thresholds"].values() if t is not None]
    assert frozen and all(t > 0 for t in frozen)  # a positive threshold, from real candidate scores
    assert set(metrics["cells"]) == {"agreement_ms2", "calibrated", "rules_pick_calibrated"}
    assert set(meta["thresholds"]) == {"0.01", "0.02", "0.05"} and meta["pick"] == "rules"
    assert (out / "tuned_rules.json").read_text() == '{"rules": {}}'  # copied, so fusion-run can reuse it


def test_train_refuses_the_test_split(tmp_path):
    with pytest.raises(SystemExit):
        train(write_run(tmp_path / "run", split="test"), n_boot=10)


def test_train_logs_to_wandb_offline(tmp_path, monkeypatch):
    pytest.importorskip("wandb")
    monkeypatch.setenv("WANDB_MODE", "offline")  # no network, no key
    monkeypatch.setenv("WANDB_DIR", str(tmp_path / "wandb"))
    monkeypatch.setenv("WANDB_SILENT", "true")
    (tmp_path / "wandb").mkdir()
    run = write_run(tmp_path / "run")
    train(run, kind="logreg", folds=4, n_boot=20, use_wandb=True)
    offline_runs = list((tmp_path / "wandb").rglob("offline-run-*"))
    assert offline_runs, "the run was recorded locally"
    assert not (run / "model" / "wandb").exists()  # nothing written into the model folder


def test_weak_industry_labels_never_carry_the_confidence():
    """Training, fusion-run and the API agree: only clearly mapped labels support an industry value."""
    values, scores = ["Banks", "Banks", "Insurance"], [0.95, 0.70, 0.40]
    assert chosen_confidence("industry", "Banks", values, scores, [True, False, False]) == 0.70
    assert (
        chosen_confidence("industry", "Banks", values, scores, [True, True, False]) == 0.0
    )  # only weak support
    assert chosen_confidence("industry", "Banks", values, scores, [False, False, False]) == 0.95
    assert np.isnan(chosen_confidence("industry", None, values, scores, [False] * 3))


def test_no_support_is_never_auto_accepted_even_at_threshold_zero():
    """Confidence 0.0 (only weak labels, or no candidate backs the value) stays review whatever the threshold."""
    from fusion_engine.agreement import accuracy_coverage_curve, threshold_for_tolerance
    from fusion_engine.decision import decide

    assert decide(0.0, "Banks", 0.0) == "review"
    assert decide(0.0, "Banks", None) == "review"
    assert decide(0.97, "Banks", 0.95) == "accept"
    # 120 unsupported but correct values: the 0.0 row would meet a 5% bound (0 of 120 wrong), yet it is never chosen
    cells = pd.DataFrame({"confidence": [0.0] * 120, "correct": [True] * 120})
    assert threshold_for_tolerance(accuracy_coverage_curve(cells), 0.05)["threshold"] is None


def test_train_copies_the_value_checks_into_the_model_folder(tmp_path):
    run = write_run(tmp_path / "run")
    train(run, kind="logreg", folds=4, n_boot=50, bench=BENCH)
    for name in ("target_schema.json", "CLDR_Country_Taxonomy.csv", "GICS_Industry_Taxonomy.csv"):
        assert (run / "model" / "schema" / name).is_file(), name


def test_train_stops_when_a_given_bench_has_no_value_checks(tmp_path):
    # A mistyped --bench in the cloud must not quietly produce a model the service would score differently
    run = write_run(tmp_path / "run")
    with pytest.raises(FileNotFoundError, match="MaDI-Bench"):
        train(run, kind="logreg", folds=4, n_boot=50, bench=tmp_path / "no-bench")
    # Checked before training, so a cloud job fails at once and leaves no half-written model folder behind
    assert not (run / "model" / "model.joblib").exists()


def test_a_bench_missing_one_value_check_file_is_refused_or_warned_about(tmp_path, caplog):
    # task_dir accepts this folder, but the country and industry taxonomies are missing
    folder = tmp_path / "bench" / "use cases" / "companies" / "base" / "input" / "schemamatching"
    folder.mkdir(parents=True)
    (folder / "target_schema.json").write_text("{}")
    with pytest.raises(FileNotFoundError, match=r"CLDR_Country_Taxonomy\.csv"):
        schema_source(tmp_path / "bench", required=True)
    with caplog.at_level("WARNING"):
        assert schema_source(tmp_path / "bench") is None
    assert "CLDR_Country_Taxonomy.csv" in caplog.text  # the warning says which file is missing
