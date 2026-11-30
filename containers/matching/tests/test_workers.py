"""Training the pairs of sources at once (--workers): the same files as one at a time."""

import json
import shutil
from pathlib import Path

import pytest

import cli
from test_borrowed import UPLOAD, _write_upload
from test_run import _match, normalized, restore_logging, run  # noqa: F401 (the fixtures)

SAME = ("candidates.csv", "pairs.csv", "membership.csv", "metrics.json", "score.json")
MEMORY_LIMIT = cli.memory_limit


@pytest.fixture(autouse=True)
def memory_is_no_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test sources need far less than 8 GiB a pair, so the runs here use processes on any machine."""
    monkeypatch.setattr(cli, "memory_limit", lambda: None)


def test_workers_zero_means_one_per_pair_to_train_at_most_one_per_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.os, "cpu_count", lambda: 16)
    assert cli.resolve_workers(0, 3) == 3
    assert cli.resolve_workers(0, 40) == 16
    assert cli.resolve_workers(2, 3) == 2
    assert cli.resolve_workers(1, 3) == 1
    assert cli.resolve_workers(0, 0) == 1  # nothing to train: no processes


def test_workers_zero_leaves_each_worker_8_gib(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(cli, "memory_limit", lambda: 32 * 10**9)  # the Vertex step's 32G
    assert cli.resolve_workers(0, 6) == 3
    monkeypatch.setattr(cli, "memory_limit", lambda: 12 * 1024**3)  # Docker Desktop
    assert cli.resolve_workers(0, 3) == 1
    monkeypatch.setattr(cli, "memory_limit", lambda: 4 * 1024**3)  # less than one pair needs: still one at a time
    assert cli.resolve_workers(0, 3) == 1
    assert cli.resolve_workers(3, 3) == 3  # a number given is used as given


def test_the_memory_limit_is_the_containers_or_else_the_machines(tmp_path: Path) -> None:
    machine = cli.os.sysconf("SC_PAGE_SIZE") * cli.os.sysconf("SC_PHYS_PAGES")
    v2, v1, missing = tmp_path / "memory.max", tmp_path / "memory.limit_in_bytes", tmp_path / "none"
    v2.write_text("34359738368\n")
    assert MEMORY_LIMIT((v2, v1)) == 32 * 1024**3
    v2.write_text("max\n")  # cgroup v2 without a limit
    assert MEMORY_LIMIT((v2, missing)) == machine
    v1.write_text("9223372036854771712\n")  # cgroup v1 without a limit
    assert MEMORY_LIMIT((missing, v1)) == machine
    v1.write_text("17179869184\n")
    assert MEMORY_LIMIT((missing, v1)) == 16 * 1024**3  # no v2 file: v1's limit
    assert MEMORY_LIMIT((missing,)) == machine


def test_pairs_trained_at_once_write_the_same_files(run: Path, normalized: Path, schema: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.os, "cpu_count", lambda: 16)  # CI runners have 2 CPUs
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
