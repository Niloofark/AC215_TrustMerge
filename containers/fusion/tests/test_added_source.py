"""A run with a source added by the upload pipeline: fusion reads every source and says which one was added."""

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from fusion_engine import run_baseline
from fusion_engine.candidates import load_normalized

FIXTURES = Path(__file__).parent / "fixtures"

RUN_ID = "upload-20261111-153012-ab12"


def _with_acme(tmp_path):
    folder = tmp_path / "normalized"
    shutil.copytree(FIXTURES / "normalized", folder)
    pd.DataFrame(
        [{"record_id": "acme:1", "source": "acme", "name": "Volkswagen AG", "country": "Germany"}]
    ).to_csv(folder / "acme.csv", index=False)
    (folder / "schema_mapping.csv").write_text(
        "source_dataset,source_column,target_dataset,target_column,score,notes\n"
        "forbes,Company,target_schema,name,0.95,llm_based_matching\n"
        "acme,ref,target_schema,id,1.0,confirmed\n"
        "acme,company_name,target_schema,name,1.0,confirmed\n"
        "acme,hq_country,target_schema,country,1.0,confirmed\n"
    )
    return folder


def test_load_normalized_reads_a_fourth_source_after_the_benchmark_ones(tmp_path):
    df = load_normalized(_with_acme(tmp_path))
    assert list(dict.fromkeys(df["source"])) == ["forbes", "dbpedia", "fullcontact", "acme"]
    old = df[df["source"] != "acme"].reset_index(drop=True)
    pd.testing.assert_frame_equal(old, load_normalized(FIXTURES / "normalized")[old.columns])


def test_a_run_with_an_added_source_records_it_in_run_json(tmp_path):
    folder = _with_acme(tmp_path)
    matching = tmp_path / "matching"
    matching.mkdir()
    membership = pd.read_csv(FIXTURES / "membership.csv", dtype=str)
    membership = pd.concat(
        [membership, pd.DataFrame([{"record_id": "acme:1", "source": "acme", "cluster_id": "c_vw"}])]
    )
    membership.to_csv(matching / "membership.csv", index=False)
    (matching / "metrics.json").write_text(
        json.dumps(
            {
                "acme__dbpedia": {
                    "mode": "borrowed",
                    "borrowed_from": "dbpedia__forbes",
                    "cutoff": 0.5,
                    "prior": 0.5,
                    "training_pairs": [0, None],
                    "reason": "Splink stopped: EMTrainingException",
                },
                "dbpedia__forbes": {
                    "mode": "trained",
                    "cutoff": 0.01,
                    "prior": 0.001,
                    "training_pairs": [312, 7750],
                },
            }
        )
    )
    out = run_baseline.main(
        [
            "--method",
            "tuned",
            "--split",
            "none",
            "--clusters",
            "pipeline",
            "--from-run",
            str(FIXTURES / "validation_run"),
            "--normalized-dir",
            str(folder),
            "--membership",
            str(matching / "membership.csv"),
            "--pairs",
            str(FIXTURES / "pairs.csv"),
            "--out-root",
            str(tmp_path / "runs"),
            "--run-id",
            RUN_ID,
            "--bench",
            str(tmp_path / "no-bench"),
            "--added-source",
            "acme",
            "--started-from",
            "app",
            "--n-boot",
            "20",
        ]
    )
    info = json.loads((out / "run.json").read_text())
    assert (info["added_source"], info["started_from"]) == ("acme", "app")
    assert list(info["matching_pairs"]) == ["acme__dbpedia"]
    assert info["matching_pairs"]["acme__dbpedia"]["borrowed_from"] == "dbpedia__forbes"
    assert "Adds the source acme (from the app)" in info["description"]
    assert "borrowed from dbpedia__forbes" in info["description"]
    assert "acme" in set(pd.read_csv(out / "candidates.csv")["source"])
    # The columns of the added source and the attributes they were mapped to, from the mapping ingestion used
    assert info["added_source_columns"] == [
        {"name": "ref", "attribute": "id"},
        {"name": "company_name", "attribute": "name"},
        {"name": "hq_country", "attribute": "country"},
    ]


def test_a_run_without_an_added_source_has_no_such_fields(tmp_path):
    out = run_baseline.main(
        [
            "--method",
            "tuned",
            "--split",
            "none",
            "--clusters",
            "pipeline",
            "--from-run",
            str(FIXTURES / "validation_run"),
            "--normalized-dir",
            str(FIXTURES / "normalized"),
            "--membership",
            str(FIXTURES / "membership.csv"),
            "--pairs",
            str(FIXTURES / "pairs.csv"),
            "--out-root",
            str(tmp_path / "runs"),
            "--run-id",
            "20261111-1530_tuned_none_pipeline",
            "--bench",
            str(tmp_path / "no-bench"),
            "--n-boot",
            "20",
        ]
    )
    assert not {"added_source", "started_from", "matching_pairs", "added_source_columns"} & set(
        json.loads((out / "run.json").read_text())
    )


def test_started_from_needs_an_added_source():
    with pytest.raises(SystemExit):
        run_baseline.parse_args(
            ["--split", "none", "--clusters", "pipeline", "--from-run", "x", "--started-from", "app"]
        )


def test_an_added_source_comes_from_the_terminal_unless_said_otherwise():
    base = ["--split", "none", "--clusters", "pipeline", "--from-run", "x", "--added-source", "acme"]
    assert run_baseline.parse_args(base).started_from == "terminal"
    assert run_baseline.parse_args([*base, "--started-from", "app"]).started_from == "app"
    assert run_baseline.parse_args(base[:-2]).added_source is None
