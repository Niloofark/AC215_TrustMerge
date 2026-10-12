"""Tests for the PyDI debug-log importer, on a small hand-written log."""

import csv
import json

from trustmerge_api.importers.pydi_debug import import_run, main

DEBUG = [
    {"type": "header", "strategy": "s"},
    {
        "group_id": "g0",
        "attribute": "_id",
        "conflict_resolution_function": "first_non_null",
        "inputs": [],
        "output": {"value": "c1"},
    },
    {
        "group_id": "g0",
        "attribute": "assets",
        "conflict_resolution_function": "prefer_higher_trust",
        "inputs": [
            {"record_id": "f1", "dataset": "forbes", "value": 3124900000000.0},
            {"record_id": "d1", "dataset": "dbpedia", "value": 1.5},
        ],
        "output": {"value": 3124900000000},
    },
    {
        "group_id": "g0",
        "attribute": "keypeople_name",
        "conflict_resolution_function": "union",
        "inputs": [{"record_id": "d1", "dataset": "dbpedia", "value": ["Ann Lee", "Bo Chan"]}],
        "output": {"value": "Ann Lee"},
    },
    {
        "group_id": "g0",
        "attribute": "match_city",
        "conflict_resolution_function": "first_non_null",
        "inputs": [{"record_id": "d1", "dataset": "dbpedia", "value": "x"}],
        "output": {"value": "x"},
    },
    {
        "group_id": "g1",
        "attribute": "_id",
        "conflict_resolution_function": "first_non_null",
        "inputs": [],
        "output": {"value": "c2"},
    },
    {
        "group_id": "g1",
        "attribute": "name",
        "conflict_resolution_function": "voting",
        "inputs": [{"record_id": "f2", "dataset": "forbes", "value": "Globex"}],
        "output": {"value": "Globex"},
    },
]
FUSED = (
    "_id,name,assets,keypeople,match_city,_fusion_sources\nc1,Acme,3124900000000,Ann Lee,x,\nc2,Globex,,,,\n"
)


def _write_inputs(tmp_path):
    (tmp_path / "fused.csv").write_text(FUSED)
    (tmp_path / "debug.jsonl").write_text("\n".join(json.dumps(d) for d in DEBUG) + "\n")
    (tmp_path / "scores.json").write_text('{"test": {"overall_accuracy_all_gold": 0.6}}')


def _rows(path):
    with path.open() as fh:
        return list(csv.DictReader(fh))


def test_import_writes_run_folder(tmp_path):
    _write_inputs(tmp_path)
    out = tmp_path / "run"
    meta = import_run(
        tmp_path / "fused.csv",
        tmp_path / "debug.jsonl",
        out,
        "P1",
        scores_path=tmp_path / "scores.json",
    )

    cands = _rows(out / "candidates.csv")
    assert [(c["cluster_id"], c["attribute"], c["record_id"], c["value"]) for c in cands] == [
        ("c1", "assets", "f1", "3124900000000"),  # float with no fraction written as an integer
        ("c1", "assets", "d1", "1.5"),
        ("c1", "keypeople", "d1", "Ann Lee|Bo Chan"),  # keypeople_name renamed, list joined
        ("c2", "name", "f2", "Globex"),
    ]  # match_city is not a target attribute and is dropped
    assert _rows(out / "membership.csv") == [
        {"record_id": "d1", "source": "dbpedia", "cluster_id": "c1"},
        {"record_id": "f1", "source": "forbes", "cluster_id": "c1"},
        {"record_id": "f2", "source": "forbes", "cluster_id": "c2"},
    ]
    assert list(_rows(out / "fused.csv")[0]) == [
        "_id",
        "name",
        "assets",
        "keypeople",
        "_fusion_sources",
    ]
    assert json.loads((out / "scores.json").read_text())["test"]["overall_accuracy_all_gold"] == 0.6
    assert meta["conflict_resolution"]["assets"] == "prefer_higher_trust"
    assert meta["conflict_resolution"]["keypeople"] == "union"
    assert (meta["n_entities"], meta["n_candidates"]) == (2, 4)


def test_cli_keeps_only_listed_clusters(tmp_path, capsys):
    _write_inputs(tmp_path)
    (tmp_path / "ids.txt").write_text("c2\n")
    main(
        [
            "--fused",
            str(tmp_path / "fused.csv"),
            "--debug",
            str(tmp_path / "debug.jsonl"),
            "--out",
            str(tmp_path / "run"),
            "--method",
            "sample",
            "--clusters",
            str(tmp_path / "ids.txt"),
        ]
    )
    assert [r["_id"] for r in _rows(tmp_path / "run" / "fused.csv")] == ["c2"]
    assert {c["cluster_id"] for c in _rows(tmp_path / "run" / "candidates.csv")} == {"c2"}
    assert "1 entities, 1 candidates" in capsys.readouterr().out
    assert not (tmp_path / "run" / "scores.json").exists()
