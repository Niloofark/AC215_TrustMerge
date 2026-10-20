import json

import pandas as pd
import pytest

from trustmerge_eval.cli import main, parse_args


def test_test_split_needs_final() -> None:
    with pytest.raises(SystemExit):
        parse_args(["fusion", "--run", "x", "--split", "test"])
    assert parse_args(["fusion", "--run", "x", "--split", "test", "--final"]).final


def test_fusion_writes_one_json(bench, tmp_path) -> None:
    gold = pd.read_csv(bench / "use cases/companies/base/input/fusion/validation_set_better_readability.csv", dtype=str)
    run = tmp_path / "20261020-0900_tuned_validation_gold"
    run.mkdir()
    fused = gold.rename(columns={"id": "_id"})
    fused.to_csv(run / "fused.csv", index=False)
    pd.DataFrame({"record_id": fused["_id"], "source": "forbes", "cluster_id": fused["_id"]}).to_csv(
        run / "membership.csv", index=False)
    out = main(["fusion", "--run", str(run), "--bench", str(bench), "--out-root", str(tmp_path / "eval")])
    result = json.loads(out.read_text())
    assert out.name == "20261020-0900_tuned_validation_gold_validation.json"
    assert result["scores"]["overall_accuracy_all_gold"] == 1.0
    assert result["madi_commit"] and str(run / "fused.csv") in result["inputs"]
    assert result["fusion_gold_version"] == "v2"


def test_matching_result_is_named_after_its_folder(bench, tmp_path) -> None:
    for folder, name, expected in (("v0_p1", None, "matching_v0_p1"), ("matching", None, "matching_membership"),
                                   ("matching", "splink_v1", "matching_splink_v1")):
        d = tmp_path / folder
        d.mkdir(exist_ok=True)
        membership = pd.DataFrame({"record_id": ["a"], "source": ["x"], "cluster_id": ["1"]})
        membership.to_csv(d / "membership.csv", index=False)
        argv = ["matching", "--membership", str(d / "membership.csv"), "--bench", str(bench),
                "--out-root", str(tmp_path / "eval")]
        out = main(argv + (["--name", name] if name else []))
        assert out.name == f"{expected}_validation.json"


def test_matching_results_do_not_claim_a_gold_version(bench, tmp_path) -> None:
    d = tmp_path / "v0_x"
    d.mkdir()
    pd.DataFrame({"record_id": ["a"], "source": ["x"], "cluster_id": ["1"]}).to_csv(d / "membership.csv", index=False)
    out = main(["matching", "--membership", str(d / "membership.csv"), "--bench", str(bench),
                "--out-root", str(tmp_path / "eval")])
    assert "fusion_gold_version" not in json.loads(out.read_text())


def test_cli_errors_are_short_messages_not_tracebacks(bench, tmp_path) -> None:
    gold = pd.read_csv(bench / "use cases/companies/base/input/fusion/validation_set_better_readability.csv", dtype=str)
    run = tmp_path / "run_on_test"
    run.mkdir()
    gold.rename(columns={"id": "_id"}).to_csv(run / "fused.csv", index=False)
    (run / "run.json").write_text(json.dumps({"split": "test"}))
    with pytest.raises(SystemExit, match="tm-eval: .*fused on the 'test' split"):
        main(["fusion", "--run", str(run), "--bench", str(bench), "--out-root", str(tmp_path / "eval")])
    with pytest.raises(SystemExit, match="tm-eval: "):
        main(["matching", "--membership", str(tmp_path / "missing.csv"), "--bench", str(bench),
              "--out-root", str(tmp_path / "eval")])
    assert not (tmp_path / "eval").exists()
