"""`fusion-run --method calibrated`: tuned rules pick, the trained model scores (fixtures, no gold)."""

import json
import shutil
from pathlib import Path

import joblib
import jsonschema
import numpy as np
import pandas as pd
import pytest

from fusion_engine.features import FEATURE_COLUMNS
from fusion_engine.model import ConfidenceModel
from fusion_engine.run_baseline import main, parse_args

SHARED = Path(__file__).resolve().parents[4] / "docs" / "shared_formats"
THRESHOLD = 0.6


def tiny_training_set(seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for c in range(40):
        for a in ["name", "city", "country"]:
            agree = int(rng.integers(1, 4))
            for s in ["forbes", "dbpedia", "fullcontact"]:
                row = {col: 0 for col in FEATURE_COLUMNS}
                row.update(
                    {
                        "cluster_id": f"c{c}",
                        "attribute": a,
                        "source": s,
                        "n_sources": 3,
                        "n_records": 3,
                        "n_agree_sources": agree,
                        "agree_share": agree / 3,
                        "valid": 1,
                        "match_prob": 1.0,
                        "match_prob_min": 1.0,
                        "match_prob_mean": 1.0,
                        "cluster_size": 3,
                        "cluster_n_sources": 3,
                        "source_set": "dbpedia+forbes+fullcontact",
                        "label": int(rng.random() < 0.2 + 0.25 * agree),
                    }
                )
                rows.append(row)
    return pd.DataFrame(rows)


@pytest.fixture
def model_dir(fixtures, tmp_path):
    folder = tmp_path / "model"
    folder.mkdir()
    joblib.dump(
        ConfidenceModel(kind="logreg", seed=0, c=1.0).fit(tiny_training_set()), folder / "model.joblib"
    )
    (folder / "model.json").write_text(
        json.dumps(
            {
                "model_version": "test-model",
                "tolerance": 0.05,
                "trained_on": "synthetic",
                "thresholds": {"0.01": None, "0.02": None, "0.05": THRESHOLD},
            }
        )
    )
    shutil.copyfile(fixtures / "validation_run" / "tuned_rules.json", folder / "tuned_rules.json")
    return folder


def run(fixtures, tmp_path, model_dir, *extra):
    return main(
        [
            "--method",
            "calibrated",
            "--model",
            str(model_dir),
            "--split",
            "none",
            "--clusters",
            "pipeline",
            "--normalized-dir",
            str(fixtures / "normalized"),
            "--membership",
            str(fixtures / "membership.csv"),
            "--pairs",
            str(fixtures / "pairs.csv"),
            "--out-root",
            str(tmp_path / "runs"),
            "--run-id",
            "20261106-1200_calibrated_none_pipeline",
            "--bench",
            str(tmp_path / "no-bench"),
            *extra,
        ]
    )


def test_candidates_get_a_score_the_api_can_read(fixtures, tmp_path, model_dir):
    out = run(fixtures, tmp_path, model_dir)
    cands = pd.read_csv(out / "candidates.csv")
    assert "score" in cands.columns and cands["score"].between(0, 1).all()


def test_decisions_use_the_calibrated_confidence_and_frozen_threshold(fixtures, tmp_path, model_dir):
    out = run(fixtures, tmp_path, model_dir)
    schema = json.loads((SHARED / "fusion_decision.schema.json").read_text())
    decisions = [json.loads(x) for x in (out / "fusion_decisions.jsonl").read_text().splitlines()]
    assert decisions
    for d in decisions:
        jsonschema.validate(d, schema)
        assert d["confidence_type"] == "calibrated" and d["model_version"] == "test-model"
        assert d["threshold"] == THRESHOLD and d["tolerance"] == 0.05  # the model's tolerance by default
        if d["chosen_value"] is None:
            assert d["decision"] == "unresolved"
        else:
            assert d["decision"] == ("accept" if d["confidence"] >= THRESHOLD else "review")
            assert any(c["score"] is not None for c in d["candidates"])
    run_info = json.loads((out / "run.json").read_text())
    assert "calibrated" in run_info["description"]
    # The app's default threshold for this run is the one the decisions used.
    assert (run_info["threshold"], run_info["tolerance"]) == (THRESHOLD, 0.05)
    assert run_info["model_version"] == "test-model"


def test_tolerance_without_a_threshold_accepts_nothing(fixtures, tmp_path, model_dir):
    out = run(fixtures, tmp_path, model_dir, "--tolerance", "0.01")
    decisions = [json.loads(x) for x in (out / "fusion_decisions.jsonl").read_text().splitlines()]
    assert all(d["decision"] != "accept" for d in decisions)
    run_info = json.loads((out / "run.json").read_text())
    assert run_info["threshold"] is None and run_info["tolerance"] == 0.01


@pytest.mark.parametrize(
    "argv",
    [
        ["--method", "calibrated"],  # no model folder
        ["--method", "tuned", "--model", "m"],  # model without calibrated
        ["--method", "calibrated", "--model", "m", "--from-run", "r"],  # rules come from the model folder
        ["--method", "calibrated", "--model", "m", "--split", "test"],  # test needs --final
    ],
)
def test_invalid_combinations_are_refused(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)
