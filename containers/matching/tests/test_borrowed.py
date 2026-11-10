"""A source too small to train a pair's model on: matching borrows a model trained in the same run."""

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

import cli
from test_run import _match, normalized, restore_logging, run  # noqa: F401 (the fixtures)

# A fourth source: two benchmark companies written differently, and one company no source has. No name equals a
# cleaned name in the other sources, so Splink finds no pairs to train these pairs on.
UPLOAD = [
    ("upload:1", "Exelon Corporation", "United States", "Chicago", "Electric Utilities"),
    ("upload:2", "Siemens Group", "Germany", "Munich", "Industrial Conglomerates"),
    ("upload:3", "Blue Harbor Bank", "United States", "Boston", "Banks"),
]
EXISTING = ("dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact")


def _write_upload(folder: Path, rows) -> None:
    pd.DataFrame([{"record_id": r[0], "source": "upload", "name": r[1], "country": r[2], "city": r[3],
                   "industry": r[4]} for r in rows],
                 columns=["record_id", "source", "name", "country", "city", "industry"]).to_csv(
        folder / "upload.csv", index=False)


@pytest.fixture(scope="module")
def three_and_four(run: Path, normalized: Path, schema: Path, restore_logging: None,
                   tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    folder = tmp_path_factory.mktemp("four") / "normalized"
    shutil.copytree(normalized, folder)
    _write_upload(folder, UPLOAD)
    return run, _match(folder, schema, folder.parent / "out")


def test_the_donor_compares_most_shared_columns_then_comes_first_by_name() -> None:
    trained = {"dbpedia__forbes": ["name", "country", "industry", "assets", "revenue"],
               "dbpedia__fullcontact": ["name", "founded", "country", "city", "industry", "keypeople"],
               "forbes__fullcontact": ["name", "country", "industry"]}
    assert cli.choose_donor(["name", "country", "city", "industry"], trained) == "dbpedia__fullcontact"
    assert cli.choose_donor(["name", "country"], trained) == "dbpedia__forbes"


def test_the_starting_chance_is_the_share_over_the_larger_table() -> None:
    assert cli.borrowed_prior(3, 2000, 1.0) == 1 / 2000
    assert cli.borrowed_prior(2000, 3, 0.5) == 0.5 / 2000


def test_existing_pairs_rows_are_identical_to_a_three_source_run(three_and_four) -> None:
    out3, out4 = three_and_four
    p4 = pd.read_csv(out4 / "pairs.csv", dtype=str, keep_default_na=False)
    old = p4[~p4["record_id_r"].str.startswith("upload:")]
    assert old.to_csv(index=False) == (out3 / "pairs.csv").read_text()


def test_the_new_pairs_are_marked_borrowed(three_and_four) -> None:
    m = json.loads((three_and_four[1] / "metrics.json").read_text())
    for pair, n_other in [("dbpedia__upload", 12), ("forbes__upload", 14), ("fullcontact__upload", 12)]:
        assert m[pair]["mode"] == "borrowed" and m[pair]["cutoff"] == 0.5, pair
        assert m[pair]["borrowed_from"] in EXISTING
        assert m[pair]["prior"] == pytest.approx(1 / n_other)
        assert m[pair]["reason"].startswith("Splink stopped")
    assert {m[p]["mode"] for p in EXISTING} == {"trained"}
    assert sorted(p.name for p in (three_and_four[1] / "models").iterdir()) == [f"{p}.json" for p in sorted(m)]


def test_a_company_that_exists_elsewhere_joins_it_and_a_new_one_stays_alone(three_and_four) -> None:
    membership = pd.read_csv(three_and_four[1] / "membership.csv", dtype=str).set_index("record_id")
    cluster = membership["cluster_id"]
    assert cluster["upload:1"] == cluster["forbes_0"]  # Exelon
    assert cluster["upload:2"] == cluster["forbes_5"]  # Siemens
    assert (cluster == cluster["upload:3"]).sum() == 1  # Blue Harbor Bank is in no source


def test_no_company_gets_two_records_of_one_source_through_a_borrowed_link(three_and_four) -> None:
    membership = pd.read_csv(three_and_four[1] / "membership.csv", dtype=str)
    with_upload = membership.groupby("cluster_id").filter(lambda g: (g["source"] == "upload").any())
    assert not with_upload.groupby("cluster_id")["source"].apply(lambda s: s.duplicated().any()).any()


@pytest.mark.parametrize(("rows", "mode"), [([], "skipped"), ([UPLOAD[2]], "borrowed")])
def test_an_empty_or_one_row_source_does_not_crash(rows, mode, normalized: Path, schema: Path, tmp_path: Path,
                                                   restore_logging: None) -> None:
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    _write_upload(folder, rows)
    out = _match(folder, schema, tmp_path / "out")
    metrics = json.loads((out / "metrics.json").read_text())
    assert {m["mode"] for p, m in metrics.items() if "upload" in p} == {mode}
    membership = pd.read_csv(out / "membership.csv", dtype=str)
    assert set(membership["record_id"]) >= {r[0] for r in rows}


def test_an_error_that_is_not_splink_refusing_to_train_stops_the_run(normalized: Path, schema: Path, tmp_path: Path,
                                                                     restore_logging: None, monkeypatch) -> None:
    # A bug or an I/O error must not pass for "too small to train" and quietly borrow a model
    def broken(*args, **kwargs):
        raise KeyError("compared_columns")

    monkeypatch.setattr(cli, "train_and_score", broken)
    with pytest.raises(KeyError, match="compared_columns"):
        _match(normalized, schema, tmp_path / "out")


def test_a_value_error_outside_splink_training_stops_the_run(normalized: Path, schema: Path, tmp_path: Path,
                                                            restore_logging: None, monkeypatch) -> None:
    # pandas and DuckDB raise ValueError for real bugs too; only Splink refusing to train may lead to borrowing
    def broken(*args, **kwargs):
        raise ValueError("shape mismatch outside training")

    monkeypatch.setattr(cli, "build_pair_settings", broken)
    with pytest.raises(ValueError, match="^shape mismatch outside training$"):
        _match(normalized, schema, tmp_path / "out")


def test_a_pair_that_trains_on_too_few_pairs_borrows_instead(normalized: Path, schema: Path, tmp_path: Path,
                                                             restore_logging: None, monkeypatch) -> None:
    # Names equal to the benchmark's, so Splink does train the new pairs, but on 2 or 3 pairs: the size check says no
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    _write_upload(folder, [("upload:1", "Exelon", "United States", "Chicago", "Electric Utilities"),
                           ("upload:2", "Siemens", "Germany", "Munich", "Industrial Conglomerates"),
                           ("upload:3", "Gannett", "United States", "McLean", "Publishing")])
    real = cli.train_and_score

    def benchmark_pairs_pass(a, b, *args, **kwargs):
        pairs, linker, info = real(a, b, *args, **kwargs)
        if "upload" not in (a, b):  # 12 companies are too few for the checks; let the benchmark pairs pass them
            info = {**info, "training_pairs": [500, 500], "untrained_levels": 0}
        return pairs, linker, info

    monkeypatch.setattr(cli, "train_and_score", benchmark_pairs_pass)
    out = _match(folder, schema, tmp_path / "out", "--min-training-pairs", "100")
    metrics = json.loads((out / "metrics.json").read_text())
    for pair in ("dbpedia__upload", "forbes__upload", "fullcontact__upload"):
        assert metrics[pair]["mode"] == "borrowed", pair
        assert metrics[pair]["reason"].startswith("training pass 1 saw"), metrics[pair]["reason"]
        assert metrics[pair]["borrowed_from"] in EXISTING
    assert {metrics[p]["mode"] for p in EXISTING} == {"trained"}
    cluster = pd.read_csv(out / "membership.csv", dtype=str).set_index("record_id")["cluster_id"]
    assert cluster["upload:1"] == cluster["forbes_0"]  # Exelon still joins Exelon
