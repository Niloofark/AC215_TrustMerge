"""The validation gate (fusion-gate): deploy a new confidence model only if it is not worse than the current one."""

import copy
import json

import pytest

from fusion_engine import gate


def metrics(**change):
    """A metrics.json like fusion-train writes, shaped after the deployed model's (train-20261111-051511)."""
    m = {
        "model_version": "current",
        "split": "validation",
        "gold_version": "v2",
        "n_companies": 100,
        "n_cells": 614,
        "candidates": {"calibrated": {"ece": 0.0414, "brier": 0.1163}},
        "headline_tolerance": 0.05,
        "frozen_threshold": {"tolerance": 0.05, "threshold": None, "accepted": 0, "error_ucb": None},
    }
    m = copy.deepcopy(m)
    for path, value in change.items():
        *parents, last = path.split("__")
        node = m
        for p in parents:
            node = node[p]
        node[last] = value
    return m


def failed(decision):
    return [r["check"] for r in decision["checks"] if not r["passed"]]


def test_a_model_as_good_as_the_current_one_is_deployed_and_accepts_nothing_without_a_threshold():
    decision = gate.check(metrics(model_version="new"), metrics())
    assert decision["deploy"] and not decision["auto_accepts"] and failed(decision) == []


def test_a_model_with_a_threshold_inside_the_promise_is_deployed_and_auto_accepts():
    better = metrics(
        frozen_threshold={"tolerance": 0.05, "threshold": 0.9, "accepted": 124, "error_ucb": 0.049}
    )
    decision = gate.check(better, metrics())
    assert decision["deploy"] and decision["auto_accepts"]


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"split": "test"}, "trained on the validation split"),
        ({"gold_version": "v1"}, "same gold version as the current model"),
        ({"n_companies": 80}, "at least 100 companies and 600 graded values"),
        ({"candidates__calibrated__ece": 0.051}, "ECE at most 0.05"),
        ({"candidates__calibrated__brier": 0.1214}, "Brier at most the current model's + 0.005"),
        (
            {"frozen_threshold": {"tolerance": 0.05, "threshold": 0.9, "accepted": 120, "error_ucb": 0.051}},
            "a threshold keeps the error bound within the tolerance",
        ),
    ],
)
def test_each_check_blocks_a_worse_model_on_its_own(change, check):
    decision = gate.check(metrics(**change), metrics())
    assert not decision["deploy"] and failed(decision) == [check]


def test_a_threshold_without_a_recorded_bound_fails_the_check_instead_of_crashing():
    odd = metrics(frozen_threshold={"tolerance": 0.05, "threshold": 0.9, "accepted": 10, "error_ucb": None})
    decision = gate.check(odd, metrics())
    assert not decision["deploy"]
    assert failed(decision) == ["a threshold keeps the error bound within the tolerance"]
    assert "no bound recorded" in decision["checks"][-1]["value"]


def test_a_model_that_accepts_fewer_values_than_the_current_one_is_blocked():
    current = metrics(
        frozen_threshold={"tolerance": 0.05, "threshold": 0.9, "accepted": 124, "error_ucb": 0.049}
    )
    decision = gate.check(metrics(), current)
    assert not decision["deploy"]
    assert failed(decision) == ["auto-accepts at least as many values at 5% as the current model"]


def test_the_brier_limit_is_inclusive():
    assert gate.check(metrics(candidates__calibrated__brier=0.1163 + gate.MAX_BRIER_INCREASE), metrics())[
        "deploy"
    ]


def write(folder, content):
    folder.mkdir()
    (folder / "metrics.json").write_text(json.dumps(content))
    return folder


def test_the_cli_writes_gate_json_and_exits_0_to_deploy(tmp_path, capsys):
    new = write(tmp_path / "new", metrics(model_version="new"))
    assert gate.main(["--candidate", str(new), "--current", str(write(tmp_path / "cur", metrics()))]) == 0
    saved = json.loads((new / "gate.json").read_text())
    assert saved["deploy"] and saved["candidate"]["model_version"] == "new"
    assert capsys.readouterr().out.strip().endswith("deploy")


def test_the_cli_exits_1_when_blocked(tmp_path, capsys):
    new = write(tmp_path / "new", metrics(candidates__calibrated__ece=0.2))
    assert gate.main(["--candidate", str(new), "--current", str(write(tmp_path / "cur", metrics()))]) == 1
    assert "FAIL  ECE at most 0.05" in capsys.readouterr().out
    assert not json.loads((new / "gate.json").read_text())["deploy"]


@pytest.mark.parametrize("broken", ["missing", "not json", "no frozen threshold"])
def test_the_cli_exits_2_when_a_metric_is_missing(tmp_path, capsys, broken):
    cur = write(tmp_path / "cur", metrics())
    new = tmp_path / "new"
    new.mkdir()
    if broken == "not json":
        (new / "metrics.json").write_text("{")
    elif broken == "no frozen threshold":
        m = metrics()
        del m["frozen_threshold"]
        (new / "metrics.json").write_text(json.dumps(m))
    assert gate.main(["--candidate", str(new), "--current", str(cur)]) == 2
    assert "fusion-gate:" in capsys.readouterr().err and not (new / "gate.json").exists()


def test_the_decision_and_reason_are_what_the_promote_step_reads():
    ok = gate.check(metrics(model_version="new"), metrics())
    assert ok["decision"] == "deploy" and ok["reason"] == "not worse than the current model"
    bad = gate.check(metrics(candidates__calibrated__ece=0.2), metrics())
    assert bad["decision"] == "reject" and bad["reason"].startswith("failed: ECE at most 0.05")


def test_out_writes_the_decision_where_the_pipeline_asks(tmp_path):
    new = write(tmp_path / "new", metrics(model_version="new"))
    # the folder does not exist yet: the gate creates it
    out = tmp_path / "elsewhere" / "deeper" / "gate.json"
    argv = ["--candidate", str(new), "--current", str(write(tmp_path / "cur", metrics())), "--out", str(out)]
    assert gate.main(argv) == 0
    assert json.loads(out.read_text())["decision"] == "deploy" and not (new / "gate.json").exists()


def test_an_out_path_that_cannot_be_written_exits_2_not_1(tmp_path, capsys):
    new = write(tmp_path / "new", metrics(model_version="new"))
    blocker = tmp_path / "a_file"
    blocker.write_text("not a folder")
    out = blocker / "gate.json"  # its parent is a file, so no folder can be made there
    argv = ["--candidate", str(new), "--current", str(write(tmp_path / "cur", metrics())), "--out", str(out)]
    assert gate.main(argv) == gate.EXIT_BAD_INPUT
    assert "fusion-gate: cannot write" in capsys.readouterr().err and not (new / "gate.json").exists()
