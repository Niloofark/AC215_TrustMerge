"""Saved models (--model-store): a pair whose inputs are unchanged is scored with its saved model, not trained."""

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

import cli
from test_run import _match, normalized, restore_logging, run  # noqa: F401 (the fixtures)

PAIRS = ("dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact")
SAME = ("candidates.csv", "pairs.csv", "membership.csv", "metrics.json")


def _store_report(out: Path) -> dict:
    return json.loads((out / "score.json").read_text())["model_store"]["pairs"]


def _count_training(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record which pairs train_and_score is called for."""
    trained, original = [], cli.train_and_score

    def counting(a, b, *args, **kwargs):
        trained.append(f"{a}__{b}")
        return original(a, b, *args, **kwargs)

    monkeypatch.setattr(cli, "train_and_score", counting)
    return trained


@pytest.fixture(scope="module")
def stored(run: Path, normalized: Path, schema: Path, restore_logging: None) -> tuple[Path, Path, Path]:
    """A run that fills an empty store, then one that loads every model from it."""
    store = normalized.parent / "store"
    first = _match(normalized, schema, normalized.parent / "store-first", "--model-store", str(store))
    second = _match(normalized, schema, normalized.parent / "store-second", "--model-store", str(store))
    return store, first, second


def test_a_store_changes_no_output(run: Path, stored) -> None:
    _, first, second = stored
    for out in (first, second):
        for name in SAME:
            assert (out / name).read_bytes() == (run / name).read_bytes(), (out.name, name)


def test_the_first_run_saves_every_pair_and_the_second_loads_them(stored) -> None:
    store, first, second = stored
    assert {p: r["loaded"] for p, r in _store_report(first).items()} == dict.fromkeys(PAIRS, False)
    assert {p: r["loaded"] for p, r in _store_report(second).items()} == dict.fromkeys(PAIRS, True)
    assert _store_report(first) == {p: {**r, "loaded": False} for p, r in _store_report(second).items()}
    for pair, report in _store_report(first).items():
        folder = store / pair / report["key"]
        meta = json.loads((folder / "meta.json").read_text())
        assert meta["key"] == report["key"] and meta["pair"] == pair
        assert set(meta["key_inputs"]["sources"]) == set(pair.split("__"))
        # The same file as models/<pair>.json: both are written as Splink writes a model
        assert (folder / "model.json").read_bytes() == (first / "models" / f"{pair}.json").read_bytes()


def test_a_loaded_model_is_not_trained_again(stored, normalized: Path, schema: Path, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    store, _, _ = stored
    trained = _count_training(monkeypatch)
    _match(normalized, schema, tmp_path / "out", "--model-store", str(store))
    assert trained == []


def test_retrain_trains_every_pair_and_overwrites(stored, normalized: Path, schema: Path, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "store"
    shutil.copytree(stored[0], store)
    trained = _count_training(monkeypatch)
    out = _match(normalized, schema, tmp_path / "out", "--model-store", str(store), "--retrain")
    assert trained == list(PAIRS)
    assert not any(r["loaded"] for r in _store_report(out).values())


def test_a_changed_source_retrains_only_its_pairs(stored, normalized: Path, schema: Path, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "store"
    shutil.copytree(stored[0], store)
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    forbes = folder / "forbes.csv"
    forbes.write_text(forbes.read_text() + "forbes_99,forbes,Acme Corp,United States,Retail,,\n")
    trained = _count_training(monkeypatch)
    out = _match(folder, schema, tmp_path / "out", "--model-store", str(store))
    assert trained == ["dbpedia__forbes", "forbes__fullcontact"]
    assert _store_report(out)["dbpedia__fullcontact"]["loaded"] is True
    # The old models stay: going back to the earlier data finds them again
    assert len(list((store / "dbpedia__forbes").iterdir())) == 2


def test_a_new_source_trains_only_its_own_pairs(stored, normalized: Path, schema: Path, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "store"
    shutil.copytree(stored[0], store)
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    # A copy of FullContact under another name: big enough to train, unlike test_borrowed's upload
    pd.read_csv(normalized / "fullcontact.csv", dtype=str).assign(
        record_id=lambda d: d["record_id"].str.replace("fullcontact", "crm"), source="crm").to_csv(
        folder / "crm.csv", index=False)
    trained = _count_training(monkeypatch)
    out = _match(folder, schema, tmp_path / "out", "--model-store", str(store))
    assert sorted(trained) == ["crm__dbpedia", "crm__forbes", "crm__fullcontact"]
    assert all(_store_report(out)[p]["loaded"] for p in PAIRS)


def test_a_half_written_model_is_trained_again(stored, normalized: Path, schema: Path, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "store"
    shutil.copytree(stored[0], store)
    key = _store_report(stored[1])["forbes__fullcontact"]["key"]
    (store / "forbes__fullcontact" / key / "meta.json").unlink()  # the save stopped before meta.json
    other = _store_report(stored[1])["dbpedia__forbes"]["key"]
    (store / "dbpedia__forbes" / other / "model.json").write_text("{}")  # changed after it was saved
    trained = _count_training(monkeypatch)
    _match(normalized, schema, tmp_path / "out", "--model-store", str(store))
    assert sorted(trained) == ["dbpedia__forbes", "forbes__fullcontact"]


@pytest.mark.parametrize("meta", ["{", "[]", "{}", '{"info": null}', '{"info": {}}', b"\xff\xfe"])
def test_a_damaged_meta_json_is_trained_again(stored, normalized: Path, schema: Path, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch, meta: str | bytes) -> None:
    store = tmp_path / "store"
    shutil.copytree(stored[0], store)
    key = _store_report(stored[1])["dbpedia__fullcontact"]["key"]
    path = store / "dbpedia__fullcontact" / key / "meta.json"
    # Truncated, not an object, without "info", not text: none of them stops matching
    path.write_bytes(meta) if isinstance(meta, bytes) else path.write_text(meta)
    trained = _count_training(monkeypatch)
    out = _match(normalized, schema, tmp_path / "out", "--model-store", str(store))
    assert trained == ["dbpedia__fullcontact"]
    assert "training again" in (out / "run.log").read_text()


def test_the_key_follows_the_inputs_not_the_cutoff(normalized: Path, schema: Path, tmp_path: Path) -> None:
    def key(folder: Path, **settings) -> str:
        args = cli.argparse.Namespace(normalized_dir=str(folder), schema=str(schema), **settings)
        return cli.model_key(args, "dbpedia", "forbes")[0]

    base = key(normalized)
    # The cutoff decides what is done with a model, not what it is
    assert key(normalized, cutoff=0.9) == base
    folder = tmp_path / "normalized"
    shutil.copytree(normalized, folder)
    (folder / "dbpedia.csv").write_text((folder / "dbpedia.csv").read_text() + "\n")
    assert key(folder) != base


def test_wandb_needs_a_store(normalized: Path, schema: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        _match(normalized, schema, tmp_path / "out", "--wandb")


def test_retrain_needs_a_store(normalized: Path, schema: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        _match(normalized, schema, tmp_path / "out", "--retrain")


def test_wandb_logs_only_the_models_trained_in_the_run(normalized: Path, schema: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    import tracking

    logged = []
    monkeypatch.setattr(tracking, "log_trained_models", lambda entries, config: logged.append(
        [e["pair"] for e in entries]))
    store = tmp_path / "store"
    _match(normalized, schema, tmp_path / "a", "--model-store", str(store), "--wandb")
    _match(normalized, schema, tmp_path / "b", "--model-store", str(store), "--wandb")
    assert logged == [list(PAIRS), []]


def test_a_wandb_failure_does_not_stop_matching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    import tracking

    def broken_init(**kwargs):
        raise RuntimeError("no network")

    monkeypatch.setitem(sys.modules, "wandb", types.SimpleNamespace(init=broken_init))
    monkeypatch.delenv("WANDB_API_KEY_SECRET", raising=False)
    entry = {"pair": "a__b", "key": "0" * 64, "dir": str(tmp_path), "meta": {"info": {}}}
    assert tracking.log_trained_models([entry], {}) is None


def test_a_store_it_cannot_write_to_does_not_stop_matching(run: Path, normalized: Path, schema: Path,
                                                           tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A local rerun of a cloud pipeline mounts the models bucket read-only
    def read_only(*args, **kwargs):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(cli, "save_model", read_only)
    out = _match(normalized, schema, tmp_path / "out", "--model-store", str(tmp_path / "store"))
    for name in SAME:
        assert (out / name).read_bytes() == (run / name).read_bytes(), name
    # Not silent: score.json and run.log both say which pairs were not saved
    assert {p: r.get("save_error") for p, r in _store_report(out).items()} == dict.fromkeys(
        PAIRS, "PermissionError: read-only file system")
    assert (out / "run.log").read_text().count("NOT SAVED") == len(PAIRS)


def test_the_code_saved_models_depend_on_is_pinned() -> None:
    # Fails when preparing, comparing or training changes. If models saved before the change would now come out
    # different, raise MODEL_FORMAT (which retires them); either way, set TRAINING_CODE_SHA256 to the new value
    assert cli.training_code_sha256() == cli.TRAINING_CODE_SHA256, (
        f"the code saved models depend on changed: raise cli.MODEL_FORMAT (now {cli.MODEL_FORMAT}) if old models "
        f"no longer fit, then set cli.TRAINING_CODE_SHA256 = \"{cli.training_code_sha256()}\"")
