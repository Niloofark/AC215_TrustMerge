"""Outputs follow docs/shared_formats (team guide). Runs the CLI on the fixtures without gold (--split none)."""

import json
from pathlib import Path

import jsonschema
import pandas as pd
import pytest

from fusion_engine.config import ATTRIBUTES
from fusion_engine.run_baseline import main, parse_args

SHARED = Path(__file__).resolve().parents[4] / "docs" / "shared_formats"


@pytest.fixture
def run_dir(fixtures, tmp_path):
    return main(
        [
            "--method",
            "tuned",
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
            "--from-run",
            str(fixtures / "validation_run"),
            "--out-root",
            str(tmp_path),
            "--run-id",
            "20261015-1430_tuned_none_pipeline",
            "--bench",
            str(tmp_path / "no-bench"),
        ]
    )


def test_fusion_decisions_match_schema(run_dir):
    schema = json.loads((SHARED / "fusion_decision.schema.json").read_text())
    lines = (run_dir / "fusion_decisions.jsonl").read_text().splitlines()
    assert lines
    for line in lines:
        jsonschema.validate(json.loads(line), schema)
    decisions = [json.loads(x) for x in lines]
    assert {d["decision"] for d in decisions} <= {"accept", "review", "unresolved"}
    assert all(d["threshold"] == 0.75 and d["tolerance"] == 0.01 for d in decisions)
    confident = [d for d in decisions if d["confidence"] >= 0.75]
    assert confident and all(d["decision"] == "accept" for d in confident)
    assert all(d["decision"] == "review" for d in decisions if d["confidence"] < 0.75)


def test_examples_match_schemas():
    for name in ("fusion_decision", "review"):
        schema = json.loads((SHARED / f"{name}.schema.json").read_text())
        jsonschema.validate(json.loads((SHARED / "examples" / f"{name}.json").read_text()), schema)


def test_output_files(run_dir):
    fused = pd.read_csv(run_dir / "fused.csv", dtype=str)
    assert list(fused.columns) == ["_id", *ATTRIBUTES]
    cands = pd.read_csv(run_dir / "candidates.csv", dtype=str)
    expected = pd.read_csv(SHARED / "examples" / "candidates.csv", nrows=0).columns.tolist()
    assert list(cands.columns) == expected
    # the API's run-folder contract (containers/api/README.md)
    assert list(cands.columns)[:5] == ["cluster_id", "attribute", "record_id", "source", "value"]
    membership = pd.read_csv(run_dir / "membership.csv", dtype=str)
    assert list(membership.columns) == ["record_id", "source", "cluster_id"]
    run_info = json.loads((run_dir / "run.json").read_text())
    assert run_info["run_id"] == "20261015-1430_tuned_none_pipeline"
    assert {"method", "description", "created_at", "threshold", "tolerance"} <= set(run_info)
    assert "model_version" not in run_info  # only calibrated runs name a model
    metrics = json.loads((run_dir / "metrics.json").read_text())
    assert run_info["threshold"] == metrics["decision_threshold"]["threshold"]
    # the app view counts what the app shows by default for this run
    assert metrics["app_view"]["threshold"] == (
        1.0 if run_info["threshold"] is None else run_info["threshold"]
    )
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["run_id"] == run_dir.name and manifest["madi_commit"].startswith("062058d")


def test_test_split_is_guarded():
    with pytest.raises(SystemExit):
        parse_args(["--split", "test"])
    with pytest.raises(SystemExit):
        parse_args(["--split", "test", "--final"])  # still needs --from-run
