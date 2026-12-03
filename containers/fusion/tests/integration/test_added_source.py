"""A run with a source added by the upload pipeline: fusion reads every source and says which one was added."""

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from fusion_engine import run_baseline
from fusion_engine.candidates import load_normalized

FIXTURES = Path(__file__).parents[1] / "fixtures"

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


# ---- a merged upload: matching's metrics.json can say "mixed" or "jev" for a pair


def write_metrics(folder: Path, pairs: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "metrics.json").write_text(json.dumps(pairs))
    (folder / "membership.csv").write_text("record_id,source,cluster_id\n")
    return folder / "membership.csv"


MIXED = {
    "acme__dbpedia": {
        "mode": "mixed",
        "borrowed_from": "dbpedia__forbes",
        "cutoff": "mixed",
        "prior": "mixed",
        "training_pairs": [10, None],
        "chunks": [
            {"chunk": "000", "mode": "trained", "borrowed_from": None, "cutoff": 0.001, "prior": 0.1},
            {
                "chunk": "001",
                "mode": "borrowed",
                "borrowed_from": "dbpedia__forbes",
                "cutoff": 0.5,
                "prior": 0.5,
            },
            {
                "chunk": "002",
                "mode": "borrowed",
                "borrowed_from": "forbes__fullcontact",
                "cutoff": 0.5,
                "prior": 0.5,
            },
        ],
    },
    "acme__forbes": {
        "mode": "trained",
        "borrowed_from": None,
        "cutoff": 0.001,
        "prior": 0.01,
        "training_pairs": [5, 5],
    },
}


def test_a_mixed_pair_where_some_chunks_borrowed_is_named_in_the_description(tmp_path):
    pairs = run_baseline._matching_pairs(write_metrics(tmp_path, MIXED), "acme")
    assert pairs["acme__dbpedia"]["mode"] == "mixed" and pairs["acme__dbpedia"]["cutoff"] == "mixed"
    assert [c["mode"] for c in pairs["acme__dbpedia"]["chunks"]] == ["trained", "borrowed", "borrowed"]
    assert "chunks" in pairs["acme__dbpedia"] and "cutoff" not in pairs["acme__dbpedia"]["chunks"][0]
    text = run_baseline._added_source_text("acme", "app", pairs)
    assert "acme__dbpedia: borrowed from dbpedia__forbes, forbes__fullcontact in 2 of 3 chunks" in text
    assert "acme__forbes" not in text


def test_a_mixed_pair_where_no_chunk_borrowed_is_not_named(tmp_path):
    mixed = {"acme__dbpedia": {**MIXED["acme__dbpedia"], "chunks": MIXED["acme__dbpedia"]["chunks"][:1]}}
    text = run_baseline._added_source_text(
        "acme", "app", run_baseline._matching_pairs(write_metrics(tmp_path, mixed), "acme")
    )
    assert text == "Adds the source acme (from the app)."


def test_a_pair_every_chunk_borrowed_lists_each_donor_and_old_metrics_still_work(tmp_path):
    all_borrowed = {"acme__dbpedia": {**MIXED["acme__dbpedia"], "mode": "borrowed", "borrowed_from": "mixed"}}
    all_borrowed["acme__dbpedia"]["chunks"] = MIXED["acme__dbpedia"]["chunks"][1:]
    pairs = run_baseline._matching_pairs(write_metrics(tmp_path / "a", all_borrowed), "acme")
    assert (
        "acme__dbpedia: borrowed from dbpedia__forbes, forbes__fullcontact."
        in run_baseline._added_source_text("acme", "app", pairs)
    )
    old = {
        "acme__dbpedia": {
            "mode": "borrowed",
            "borrowed_from": "dbpedia__forbes",
            "cutoff": 0.5,
            "prior": 0.5,
            "training_pairs": [0, None],
        }
    }
    pairs = run_baseline._matching_pairs(write_metrics(tmp_path / "b", old), "acme")
    assert "chunks" not in pairs["acme__dbpedia"]
    assert "acme__dbpedia: borrowed from dbpedia__forbes." in run_baseline._added_source_text(
        "acme", "terminal", pairs
    )


def test_a_pair_jev_decided_is_never_called_borrowed(tmp_path):
    jev = {
        "acme__dbpedia": {
            "mode": "jev",
            "cutoff": 0.5,
            "prior": None,
            "borrowed_from": "dbpedia__forbes",
            "training_pairs": None,
            "splink_mode": "borrowed",
            "splink_cutoff": 0.5,
            "chunks": [{"chunk": "000", "mode": "borrowed", "borrowed_from": "dbpedia__forbes"}],
        },
        "acme__forbes": {"mode": "jev", "cutoff": 0.5, "splink_mode": "trained", "splink_cutoff": 0.001},
    }
    pairs = run_baseline._matching_pairs(write_metrics(tmp_path, jev), "acme")
    assert pairs["acme__dbpedia"]["mode"] == "jev" and pairs["acme__dbpedia"]["splink_mode"] == "borrowed"
    assert pairs["acme__forbes"]["splink_cutoff"] == 0.001
    text = run_baseline._added_source_text("acme", "app", pairs)
    assert (
        text
        == "Adds the source acme (from the app); acme__dbpedia: links decided by Jev, acme__forbes: links decided by Jev."
    )
    assert "borrowed" not in text


def test_old_metrics_without_splink_fields_get_no_such_keys(tmp_path):
    old = {"acme__dbpedia": {"mode": "borrowed", "borrowed_from": "dbpedia__forbes", "cutoff": 0.5}}
    pairs = run_baseline._matching_pairs(write_metrics(tmp_path, old), "acme")
    assert not {"splink_mode", "splink_cutoff", "chunks"} & set(pairs["acme__dbpedia"])
