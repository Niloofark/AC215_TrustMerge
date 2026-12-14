"""The validation gate: a newly trained confidence model is deployed only if it is not worse than the current one.

    fusion-gate --candidate <new model folder> --current <deployed model folder>

Reads the two folders' metrics.json (written by fusion-train: out-of-fold numbers on the validation companies) and
writes <candidate>/gate.json (or --out, creating its folder) with the decision ("decision": "deploy" or "reject", and
"reason") and every check; the training pipeline's Promote step reads "decision". "decision" is the field to read;
"deploy" (true or false) is kept for older callers and always agrees with it. "reason" names only the first failed
check; "checks" lists all of them. Exit 0: deploy; 1: blocked; 2: a folder or metric is missing, or the decision cannot
be written. Team decision (MS5, option A): a model whose 5% threshold is null may still be deployed, because it then
auto-accepts nothing and every value goes to review; what it may not do is make the confidence worse.

The checks and their thresholds:
- the model was trained on the validation split, on the same gold version as the current one, with at least
  MIN_COMPANIES companies and MIN_CELLS graded values (never on the test split);
- calibration: the expected calibration error (ECE) of its out-of-fold probabilities is at most MAX_ECE;
- probability quality: its Brier score is at most the current model's plus MAX_BRIER_INCREASE;
- automation: it auto-accepts at least as many graded values at its frozen 5% threshold as the current model;
- the 5% promise: if it has a threshold, the 95% upper bound on the error of the accepted values is at most 5%.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

MIN_COMPANIES = 100
MIN_CELLS = 600
MAX_ECE = 0.05
MAX_BRIER_INCREASE = 0.005
EXIT_DEPLOY, EXIT_BLOCKED, EXIT_BAD_INPUT = 0, 1, 2


class GateInputError(ValueError):
    """A folder or a metric the gate needs is missing."""


def read_metrics(folder: str | Path) -> dict[str, Any]:
    path = Path(folder) / "metrics.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GateInputError(f"{path} not found: is this a folder written by fusion-train?") from None
    except ValueError:
        raise GateInputError(f"{path} is not JSON") from None


def _summary(metrics: dict[str, Any]) -> dict[str, Any]:
    try:
        probs = metrics["candidates"]["calibrated"]
        frozen = metrics["frozen_threshold"]
        return {
            "model_version": metrics.get("model_version"),
            "split": metrics["split"],
            "gold_version": metrics.get("gold_version"),
            "n_companies": int(metrics["n_companies"]),
            "n_cells": int(metrics["n_cells"]),
            "ece": float(probs["ece"]),
            "brier": float(probs["brier"]),
            "tolerance": float(metrics.get("headline_tolerance", frozen["tolerance"])),
            "threshold": frozen["threshold"],
            "accepted": int(frozen.get("accepted") or 0),
            "error_ucb": frozen.get("error_ucb"),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise GateInputError(f"metrics.json lacks {exc}") from None


def check(candidate: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The gate's decision for two metrics.json contents: {"deploy": bool, "checks": [...], ...}."""
    new, old = _summary(candidate), _summary(current)
    checks = [
        ("trained on the validation split", new["split"] == "validation", f"split {new['split']}"),
        (
            "same gold version as the current model",
            new["gold_version"] == old["gold_version"],
            f"{new['gold_version']} (current {old['gold_version']})",
        ),
        (
            f"at least {MIN_COMPANIES} companies and {MIN_CELLS} graded values",
            new["n_companies"] >= MIN_COMPANIES and new["n_cells"] >= MIN_CELLS,
            f"{new['n_companies']} companies, {new['n_cells']} values",
        ),
        (f"ECE at most {MAX_ECE}", new["ece"] <= MAX_ECE, f"ECE {new['ece']:.4f}"),
        (
            f"Brier at most the current model's + {MAX_BRIER_INCREASE}",
            new["brier"] <= old["brier"] + MAX_BRIER_INCREASE,
            f"Brier {new['brier']:.4f} (current {old['brier']:.4f})",
        ),
        (
            f"auto-accepts at least as many values at {new['tolerance']:.0%} as the current model",
            new["accepted"] >= old["accepted"],
            f"{new['accepted']} (current {old['accepted']})",
        ),
        (
            "a threshold keeps the error bound within the tolerance",
            new["threshold"] is None
            or (new["error_ucb"] is not None and new["error_ucb"] <= new["tolerance"] + 1e-12),
            "no threshold: accepts nothing"
            if new["threshold"] is None
            else f"no bound recorded for threshold {new['threshold']}"
            if new["error_ucb"] is None
            else f"bound {new['error_ucb']:.4f} at threshold {new['threshold']}",
        ),
    ]
    rows = [{"check": name, "passed": bool(ok), "value": value} for name, ok, value in checks]
    deploy = all(r["passed"] for r in rows)
    first_failed = next((r for r in rows if not r["passed"]), None)
    return {
        "deploy": deploy,
        "decision": "deploy" if deploy else "reject",
        "reason": "not worse than the current model"
        if deploy
        else f"failed: {first_failed['check']} ({first_failed['value']})",
        "auto_accepts": new["threshold"] is not None,
        "candidate": new,
        "current": old,
        "checks": rows,
        "rule": "MS5 option A: not worse than the current model; a model with no threshold accepts nothing",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--candidate", required=True, help="the newly trained model folder (fusion-train output)")
    ap.add_argument("--current", required=True, help="the deployed model folder")
    ap.add_argument("--out", default=None, help="where to write the decision (default <candidate>/gate.json)")
    args = ap.parse_args(argv)
    try:
        decision = check(read_metrics(args.candidate), read_metrics(args.current))
    except GateInputError as exc:
        print(f"fusion-gate: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    out = Path(args.out) if args.out else Path(args.candidate) / "gate.json"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(decision, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"fusion-gate: cannot write {out}: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    for row in decision["checks"]:
        print(f"{'PASS' if row['passed'] else 'FAIL'}  {row['check']}: {row['value']}")
    print("deploy" if decision["deploy"] else "blocked: the current model stays")
    return EXIT_DEPLOY if decision["deploy"] else EXIT_BLOCKED


def cli() -> None:
    raise SystemExit(main())
