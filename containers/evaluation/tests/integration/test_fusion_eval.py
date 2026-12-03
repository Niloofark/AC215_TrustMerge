import json

import pandas as pd
import pytest

from trustmerge_eval.fusion_eval import SplitMismatch, evaluate_run, gold_version

GOLD_CSV = "use cases/companies/base/input/fusion/validation_set_better_readability.csv"


def _run_from_gold(bench, tmp_path, breaks: int = 0):
    """A run folder whose fused.csv is the validation gold itself (optionally with some names broken)."""
    gold = pd.read_csv(bench / GOLD_CSV, dtype=str)
    fused = gold.rename(columns={"id": "_id"})
    if breaks:
        fused.loc[: breaks - 1, "name"] = "Not The Right Company"
    run = tmp_path / "run"
    run.mkdir()
    fused.to_csv(run / "fused.csv", index=False)
    # each gold company is one cluster holding its own (Forbes) record, so the scorer can find the anchor
    pd.DataFrame({"record_id": fused["_id"], "source": "forbes", "cluster_id": fused["_id"]}).to_csv(
        run / "membership.csv", index=False
    )
    return run, len(gold)


def test_gold_as_submission_scores_perfectly(bench, tmp_path) -> None:
    run, n = _run_from_gold(bench, tmp_path)
    scores = evaluate_run(run, bench, "validation")
    assert scores["n_gold"] == n == 100
    assert scores["gold_coverage"] == 1.0
    assert scores["overall_accuracy_all_gold"] == 1.0


def test_wrong_values_lower_the_score(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path, breaks=10)
    scores = evaluate_run(run, bench, "validation")
    assert scores["overall_accuracy_all_gold"] < 1.0
    assert scores["per_attribute_accuracy_all_gold"]["name"] == 0.9


def test_reports_whether_the_runs_own_scores_agree(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    (run / "scores.json").write_text(json.dumps({"validation": {"overall_accuracy_all_gold": 0.5}}))
    assert evaluate_run(run, bench, "validation")["run_scores_json_agrees"] is False
    (run / "scores.json").write_text(json.dumps({"validation": {"overall_accuracy_all_gold": 1.0}}))
    assert evaluate_run(run, bench, "validation")["run_scores_json_agrees"] is True


def test_a_run_is_graded_only_on_its_own_split(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    (run / "run.json").write_text(json.dumps({"split": "test"}))
    with pytest.raises(SplitMismatch):
        evaluate_run(run, bench, "validation")
    (run / "run.json").write_text(json.dumps({"split": "validation"}))
    assert evaluate_run(run, bench, "validation")["overall_accuracy_all_gold"] == 1.0


def test_gold_version_is_read(bench) -> None:
    assert gold_version(bench) == "v2"


def test_a_run_without_gold_or_with_a_broken_run_json_is_refused(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    (run / "run.json").write_text(json.dumps({"split": "none"}))
    with pytest.raises(SplitMismatch, match="nothing to grade"):
        evaluate_run(run, bench, "validation")
    (run / "run.json").write_text("{not json")
    with pytest.raises(SplitMismatch, match=r"not a readable run\.json"):
        evaluate_run(run, bench, "validation")


def test_a_run_json_with_invalid_bytes_is_refused(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    (run / "run.json").write_bytes(b"\xff\xfe not utf-8")
    with pytest.raises(SplitMismatch, match=r"not a readable run\.json"):
        evaluate_run(run, bench, "validation")


def test_a_broken_scores_json_does_not_stop_grading(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    (run / "scores.json").write_text("[1, 2]")
    scores = evaluate_run(run, bench, "validation")
    assert scores["overall_accuracy_all_gold"] == 1.0
    assert scores["run_scores_json_agrees"] is None and "could not be read" in scores["run_scores_json_note"]
    (run / "scores.json").write_text(json.dumps({"test": {"overall_accuracy_all_gold": 0.8}}))
    scores = evaluate_run(run, bench, "validation")
    assert (
        scores["run_scores_json_agrees"] is None
        and "no overall_accuracy_all_gold" in scores["run_scores_json_note"]
    )


def test_a_run_without_scores_json_has_no_agreement_key(bench, tmp_path) -> None:
    run, _ = _run_from_gold(bench, tmp_path)
    assert "run_scores_json_agrees" not in evaluate_run(run, bench, "validation")
