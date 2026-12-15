"""The Promote step: a model becomes current only when the gate's decision says deploy."""

import json
from pathlib import Path

import pytest

from promote import promote_model

promote = promote_model.python_func
NEW = "20261214-090000_tuned_validation_pipeline__logreg"
OLD = "20261111-051511_tuned_validation_pipeline__logreg"


def model_folder(root: Path, name: str, gate: dict | None) -> Path:
    folder = root / name
    (folder / "schema").mkdir(parents=True)
    (folder / "model.json").write_text(json.dumps({"model_version": name}))
    (folder / "model.joblib").write_bytes(b"weights of " + name.encode())
    (folder / "schema" / "target_schema.json").write_text("{}")
    if gate is not None:
        (folder / "gate.json").write_text(json.dumps(gate))
    return folder


@pytest.fixture
def root(tmp_path) -> Path:
    """The models bucket as the /gcs/ mount shows it, with OLD already current."""
    root = tmp_path / "trustmerge-models"
    model_folder(root, OLD, gate=None)
    (root / "current.json").write_text(json.dumps({"model": OLD}))
    return root


def files(root: Path) -> dict[Path, bytes]:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_an_accepted_model_becomes_current_and_the_pointer_records_it(root):
    gate = {"decision": "deploy", "reason": "not worse than the current model"}
    new = model_folder(root, NEW, gate)
    models_before = {k: v for k, v in files(root).items() if k.name != "current.json"}
    assert promote(model_dir=str(new), models_root=str(root), commit="abc123def456") == NEW
    # Only the pointer changes: no model folder is copied or touched, and there is no current/ folder to half-write
    assert {k: v for k, v in files(root).items() if k.name != "current.json"} == models_before
    assert not (root / "current").exists()
    record = json.loads((root / "current.json").read_text())
    assert record["model"] == NEW
    assert record["path"] == f"gs://trustmerge-models/{NEW}"
    assert record["gate"] == gate
    assert record["commit"] == "abc123def456"
    assert record["previous"] == OLD
    assert record["promoted_at"].endswith("Z")
    assert not (root / "current.json.tmp").exists()


@pytest.mark.parametrize("decision", ["reject", None, "Deploy"])
def test_anything_but_deploy_leaves_the_current_model_and_pointer_unchanged(root, decision):
    before = files(root)
    new = model_folder(root, NEW, {"decision": decision, "reason": "worse on validation"})
    assert promote(model_dir=str(new), models_root=str(root), commit="abc") == ""
    assert {k: v for k, v in files(root).items() if NEW not in str(k)} == before


def test_a_model_without_a_gate_decision_is_never_promoted(root):
    new = model_folder(root, NEW, gate=None)
    with pytest.raises(RuntimeError, match="the Gate step has to run before Promote"):
        promote(model_dir=str(new), models_root=str(root), commit="abc")
    assert json.loads((root / "current.json").read_text()) == {"model": OLD}


def test_a_folder_that_is_not_a_model_is_refused(root):
    folder = root / NEW
    folder.mkdir()
    (folder / "gate.json").write_text(json.dumps({"decision": "deploy"}))
    with pytest.raises(RuntimeError, match=r"has no model\.json"):
        promote(model_dir=str(folder), models_root=str(root), commit="abc")
    assert json.loads((root / "current.json").read_text()) == {"model": OLD}


def test_a_model_outside_the_models_root_is_refused(root, tmp_path):
    elsewhere = model_folder(tmp_path / "elsewhere", NEW, {"decision": "deploy", "reason": "ok"})
    with pytest.raises(RuntimeError, match="not a model folder in"):
        promote(model_dir=str(elsewhere), models_root=str(root), commit="abc")
    assert json.loads((root / "current.json").read_text()) == {"model": OLD}


def test_the_first_promotion_creates_the_pointer_and_has_no_previous(tmp_path):
    root = tmp_path / "trustmerge-models"
    new = model_folder(root, NEW, {"decision": "deploy", "reason": "not worse than the current model"})
    assert promote(model_dir=str(new), models_root=str(root), commit="abc") == NEW
    assert json.loads((root / "current.json").read_text())["previous"] is None
