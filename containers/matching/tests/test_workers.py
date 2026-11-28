"""Training the pairs of sources at once (--workers): the same files as one at a time."""

import json
import shutil
from pathlib import Path

import pytest

import cli
from test_borrowed import UPLOAD, _write_upload
from test_run import _match, normalized, restore_logging, run  # noqa: F401 (the fixtures)

SAME = ("candidates.csv", "pairs.csv", "membership.csv", "metrics.json", "score.json")


def test_workers_zero_means_one_per_pair_to_train_at_most_one_per_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.os, "cpu_count", lambda: 16)
    assert cli.resolve_workers(0, 3) == 3
    assert cli.resolve_workers(0, 40) == 16
    assert cli.resolve_workers(2, 3) == 2
    assert cli.resolve_workers(1, 3) == 1
    assert cli.resolve_workers(0, 0) == 1  # nothing to train: no processes


def test_pairs_trained_at_once_write_the_same_files(run: Path, normalized: Path, schema: Path) -> None:
    out = _match(normalized, schema, normalized.parent / "workers", "--workers", "0")
    for name in SAME:
        assert (out / name).read_bytes() == (run / name).read_bytes(), name
    for pair in ("dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact"):
        trained = json.loads((out / "models" / f"{pair}.json").read_text())
        alone = json.loads((run / "models" / f"{pair}.json").read_text())
        for model in (trained, alone):
            model["linker_uid"] = None  # Splink's random ID of the Linker that trained it
        assert trained == alone, pair
    log = (out / "run.log").read_text()
    assert "training 3 pairs in 3 processes" in log
    assert "dbpedia-forbes compares" in log  # the workers' lines are in run.log too


def test_a_pair_splink_refuses_in_a_worker_still_borrows(normalized: Path, schema: Path, tmp_path: Path,
                                                         restore_logging: None) -> None:
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    _write_upload(folder, UPLOAD)
    one = _match(folder, schema, tmp_path / "one")
    many = _match(folder, schema, tmp_path / "many", "--workers", "0")
    for name in SAME:
        assert (many / name).read_bytes() == (one / name).read_bytes(), name
    modes = {p: m["mode"] for p, m in json.loads((many / "metrics.json").read_text()).items() if "mode" in m}
    assert modes["dbpedia__upload"] == "borrowed"


def test_with_a_store_only_the_pairs_without_a_saved_model_go_to_workers(run: Path, normalized: Path, schema: Path,
                                                                        tmp_path: Path) -> None:
    store = tmp_path / "store"
    _match(normalized, schema, tmp_path / "fill", "--model-store", str(store), "--workers", "0")
    out = _match(normalized, schema, tmp_path / "again", "--model-store", str(store), "--workers", "0")
    assert "processes" not in (out / "run.log").read_text()
    for name in ("pairs.csv", "membership.csv", "metrics.json"):
        assert (out / name).read_bytes() == (run / name).read_bytes(), name


def test_workers_cannot_be_negative(normalized: Path, schema: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        _match(normalized, schema, tmp_path / "out", "--workers", "-1")
