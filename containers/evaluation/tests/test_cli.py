import json

import pandas as pd
import pytest

from trustmerge_eval.cli import main, parse_args


def test_test_split_needs_final():
    with pytest.raises(SystemExit):
        parse_args(["fusion", "--run", "x", "--split", "test"])
    assert parse_args(["fusion", "--run", "x", "--split", "test", "--final"]).final


def test_fusion_writes_one_json(bench, tmp_path):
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
