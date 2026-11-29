"""Train and evaluate the calibrated confidence model on a validation run (`fusion-train`).

    fusion-features --run /data/runs/<run_id>          # features.csv with labels (validation split)
    fusion-train    --run /data/runs/<run_id>          # writes /data/runs/<run_id>/model/

What it does:
1. Out-of-fold predictions by company (5 folds): every candidate gets P(correct) from a model that never saw
   its company. The thresholds (step 3) and the tuned rules are still chosen on these validation companies, so
   accuracy and auto-accept counts are validation results; the test split confirms them once (MS5).
2. Per graded cell, the candidate with the highest P(correct) is chosen; its probability is the confidence.
3. Compared with the MS2 agreement confidence of the same run (cells.csv): accuracy, calibration, and how many
   values can be auto-accepted at 1%, 2% and 5% error (one-sided 95% upper bound, as in MS2).
4. The final model is fitted on all labelled candidates and saved with the threshold for --tolerance.

The tuned rules still pick each value (option B, decided 6 Nov); the model gives the confidence. The run's
tuned_rules.json is copied into the model folder, so `fusion-run --method calibrated --model <folder>` has
everything it needs: rules, model and frozen thresholds.

Outputs in <out> (default <run>/model/): model.joblib, model.json, tuned_rules.json, schema/ (value checks for
serving), metrics.json, oof_candidates.csv, oof_cells.csv, curve.csv, curve_rules_pick.csv, reliability.csv,
coefficients.csv, and reliability.png when matplotlib is installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from . import __version__
from .agreement import accuracy_coverage_curve, bootstrap_ratio, threshold_for_tolerance
from .benchmark_adapter import task_dir
from .config import DEFAULT_BENCH, MADI_COMMIT, SEED, TOLERANCES
from .model import (
    CATEGORICAL,
    KINDS,
    N_FOLDS,
    NUMERIC,
    ConfidenceModel,
    cross_validate,
    probability_scores,
    reliability_bins,
)
from .scoring import values_agree

log = logging.getLogger(__name__)
DEFAULT_TOLERANCE = 0.05  # headline for the model (proposal); 1% and 2% are reported too


def choose_per_cell(oof: pd.DataFrame) -> pd.DataFrame:
    """Per (cluster_id, attribute): the candidate with the highest P(correct). Ties: the earlier row."""
    best = oof.sort_values("p_correct", ascending=False, kind="stable").drop_duplicates(
        ["cluster_id", "attribute"]
    )
    return best[["cluster_id", "attribute", "source", "value", "p_correct", "label", "valid"]].rename(
        columns={
            "source": "chosen_source_calibrated",
            "value": "chosen_value_calibrated",
            "p_correct": "confidence_calibrated",
            "label": "correct_calibrated",
            "valid": "valid_calibrated",
        }
    )


def rules_pick_confidence(cells: pd.DataFrame, scored: pd.DataFrame) -> pd.Series:
    """Confidence of the value the rules chose, exactly as fusion-run and the API compute it (chosen_confidence),
    so the thresholds frozen here match the decisions made with them."""
    groups = {k: g for k, g in scored.groupby(["cluster_id", "attribute"])}
    out = []
    for cid, attr, chosen in zip(cells["cluster_id"], cells["attribute"], cells["chosen_value"], strict=True):
        g = groups.get((cid, attr))
        out.append(
            np.nan
            if g is None
            else chosen_confidence(attr, chosen, g["value"], g["p_correct"], g["industry_weak"].astype(bool))
        )
    return pd.Series(out, index=cells.index, dtype=float)


def chosen_confidence(attribute: str, chosen, values, scores, weak) -> float:
    """Confidence of a chosen value: the highest score among candidates that state the same fact.

    Ambiguously mapped industry labels (weak) never count, so a value backed only by them gets 0.0 and is never
    auto-accepted (industry.py, mode "flagged"). 0.0 is also what the API shows: it compares the fused value with
    candidates.csv's `value`, which holds the source's raw label for weak rows (industry.for_app), so weak rows
    never agree there either (containers/api, runs.build_cell). No chosen value -> NaN (unresolved)."""
    if chosen is None or (isinstance(chosen, float) and np.isnan(chosen)):
        return np.nan
    supporting = [
        float(s)
        for v, s, w in zip(values, scores, weak, strict=True)
        if not w and values_agree(attribute, v, chosen)
    ]
    return max(supporting, default=0.0)


def cell_table(cells: pd.DataFrame, chosen: pd.DataFrame) -> pd.DataFrame:
    """All graded cells of the run (cells.csv), with the MS2 result next to the calibrated one.
    A cell without candidates has no confidence and counts as wrong, as in MS2."""
    c = cells.copy()
    c["cluster_id"] = c["cluster_id"].astype("string")
    chosen = chosen.astype({"cluster_id": "string"})
    out = c.merge(chosen, on=["cluster_id", "attribute"], how="left")
    out["correct_calibrated"] = out["correct_calibrated"].fillna(0).astype(bool)
    out["correct"] = out["correct"].astype(str).str.lower().isin(["true", "1"])
    return out


def compare(cells: pd.DataFrame, n_boot: int) -> dict:
    """Accuracy and auto-accept results for the MS2 agreement confidence and the calibrated model."""
    ones = pd.Series(1.0, index=cells.index)
    out = {}
    for name, conf, correct in [
        ("agreement_ms2", "confidence", "correct"),
        ("calibrated", "confidence_calibrated", "correct_calibrated"),
    ]:
        curve = accuracy_coverage_curve(cells, conf, correct)
        res = {
            "accuracy": float(cells[correct].mean()),
            "accuracy_ci95": bootstrap_ratio(cells, cells[correct], ones, n_boot=n_boot),
            "thresholds": [threshold_for_tolerance(curve, t, "ucb") for t in TOLERANCES],
        }
        has = cells[conf].notna()
        if has.any():
            res["calibration_cells"] = probability_scores(
                cells.loc[has, conf].to_numpy(), cells.loc[has, correct].astype(int).to_numpy()
            )
        out[name] = res
    return out


SCHEMA_FILES = ("target_schema.json", "CLDR_Country_Taxonomy.csv", "GICS_Industry_Taxonomy.csv")


def schema_source(bench: str | Path, required: bool = False) -> Path | None:
    """The benchmark folder that holds the value checks, or None (with a warning) if it is missing.

    required: stop instead (a --bench given on purpose). train() calls this before training, so a wrong --bench
    fails at once rather than after the training job has run; fusion-serve refuses a model folder without them."""
    try:
        src = task_dir(bench) / "input" / "schemamatching"
    except FileNotFoundError as e:
        src, problem = None, e
    else:
        missing = [name for name in SCHEMA_FILES if not (src / name).is_file()]
        problem = FileNotFoundError(f"{', '.join(missing)} not in {src}") if missing else None
    if problem is None:
        return src
    if required:
        raise FileNotFoundError(
            f"MaDI-Bench value checks missing at {bench} ({problem}): --bench must point at the "
            "benchmark, whose value checks go into the model folder for fusion-serve"
        ) from problem
    log.warning(
        "MaDI-Bench value checks missing at %s (%s): the model folder has no schema files", bench, problem
    )
    return None


def copy_schema_files(src: Path, dest: Path) -> None:
    """The value-check files from a folder schema_source() found, into the model folder's schema/."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in SCHEMA_FILES:
        shutil.copyfile(src / name, dest / name)


def copy_schema(bench: str | Path, dest: Path, required: bool = False) -> bool:
    """Copy the benchmark's value checks into the model folder, so serving needs only that folder."""
    src = schema_source(bench, required)
    if src is None:
        return False
    copy_schema_files(src, dest)
    return True


def git_sha() -> str | None:
    """The commit of the code (GIT_SHA from docker-shell.sh, else git), recorded with each W&B run."""
    if os.environ.get("GIT_SHA"):
        return os.environ["GIT_SHA"]
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
                cwd=Path(__file__).parent,
                timeout=5,
            ).stdout.strip()
            or None
        )
    except (OSError, subprocess.SubprocessError):
        return None


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_plot(table: pd.DataFrame, path: Path) -> bool:
    """Reliability diagram (needs matplotlib: `uv sync --group analysis`)."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        log.info("matplotlib not installed: skipping %s (reliability.csv has the same data)", path.name)
        return False
    fig, ax = plt.subplots(figsize=(4.5, 4.5))
    ax.plot([0, 1], [0, 1], "--", color="grey", label="perfect calibration")
    ax.plot(table["mean_predicted"], table["fraction_correct"], "o-", label="calibrated model (out-of-fold)")
    for _, r in table.iterrows():
        ax.annotate(
            str(int(r["count"])),
            (r["mean_predicted"], r["fraction_correct"]),
            fontsize=7,
            textcoords="offset points",
            xytext=(4, -10),
        )
    ax.set(
        xlabel="predicted P(correct)",
        ylabel="share actually correct",
        xlim=(0, 1),
        ylim=(0, 1),
        title="Reliability diagram (candidates)",
    )
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def train(
    run_dir: str | Path,
    out_dir: str | Path | None = None,
    kind: str = "logreg",
    folds: int = N_FOLDS,
    tolerance: float = DEFAULT_TOLERANCE,
    seed: int = SEED,
    n_boot: int = 2000,
    use_wandb: bool = False,
    bench: str | Path | None = None,
) -> dict:
    # A bench given on purpose must hold the checks, and is checked before any training; the default one may be
    # missing (a warning, as before)
    schema_bench = schema_source(bench if bench is not None else DEFAULT_BENCH, required=bench is not None)
    run_dir = Path(run_dir)
    out = Path(out_dir) if out_dir else run_dir / "model"
    out.mkdir(parents=True, exist_ok=True)
    feats_path, cells_path = run_dir / "features.csv", run_dir / "cells.csv"
    if not feats_path.is_file():
        raise SystemExit(f"{feats_path} not found: run `fusion-features --run {run_dir}` first")
    feats = pd.read_csv(feats_path, dtype={"cluster_id": str, "record_id": str, "value": str})
    run_info = (
        json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        if (run_dir / "run.json").is_file()
        else {}
    )
    manifest = run_dir / "manifest.json"
    gold_version = (
        json.loads(manifest.read_text(encoding="utf-8")).get("gold_version") if manifest.is_file() else None
    )
    if run_info.get("split") == "test":
        raise SystemExit("never train on the test split: train on a validation run")
    labelled = feats[feats["label"].notna()]
    if labelled.empty:
        raise SystemExit(f"{feats_path} has no labels: train on a validation run")
    log.info(
        "training %s on %d labelled candidates from %d companies (%d folds by company)",
        kind,
        len(labelled),
        labelled["cluster_id"].nunique(),
        folds,
    )

    # 1. out-of-fold predictions
    oof = cross_validate(labelled, kind, folds, seed)
    oof.to_csv(out / "oof_candidates.csv", index=False)
    y = oof["label"].to_numpy()
    candidates = {
        "calibrated": probability_scores(oof["p_correct"].to_numpy(), y),
        "uncalibrated": probability_scores(oof["p_uncalibrated"].to_numpy(), y),
    }
    rel = reliability_bins(oof["p_correct"].to_numpy(), y)
    rel.to_csv(out / "reliability.csv", index=False)

    # 2-3. cells, compared with MS2
    cells = cell_table(pd.read_csv(cells_path), choose_per_cell(oof))
    cells["confidence_rules_pick"] = rules_pick_confidence(cells, oof)
    cells.to_csv(out / "oof_cells.csv", index=False)
    comparison = compare(cells, n_boot)
    accuracy_coverage_curve(cells, "confidence_calibrated", "correct_calibrated").to_csv(
        out / "curve.csv", index=False
    )

    # 4. final model on everything, Platt on the out-of-fold scores
    model = ConfidenceModel(kind=kind, seed=seed).fit(labelled, oof_raw=oof["raw"].to_numpy())
    joblib.dump(model, out / "model.joblib")
    coefs = model.coefficients()
    if len(coefs):
        coefs.rename("weight").to_csv(out / "coefficients.csv", index_label="input")
    if schema_bench is not None:
        copy_schema_files(schema_bench, out / "schema")
    if (run_dir / "tuned_rules.json").is_file():
        shutil.copyfile(run_dir / "tuned_rules.json", out / "tuned_rules.json")
    else:
        log.warning(
            "%s has no tuned_rules.json: fusion-run --method calibrated needs one in the model folder",
            run_dir,
        )
    # thresholds frozen for every tolerance, from the rules' pick scored by the model (out-of-fold)
    rule_curve = accuracy_coverage_curve(cells, "confidence_rules_pick", "correct")
    rule_curve.to_csv(out / "curve_rules_pick.csv", index=False)
    frozen = [threshold_for_tolerance(rule_curve, t, "ucb") for t in TOLERANCES]
    comparison["rules_pick_calibrated"] = {
        "accuracy": float(cells["correct"].mean()),
        "thresholds": frozen,
        "accuracy_ci95": comparison["agreement_ms2"]["accuracy_ci95"],
    }
    chosen = next(t for t in frozen if t["tolerance"] == tolerance)

    created = datetime.now(UTC).isoformat(timespec="seconds")
    meta = {
        "model_version": f"{run_dir.name}__{kind}",
        "created_utc": created,
        "kind": kind,
        "c": model.c,
        "c_scores": {str(k): v for k, v in model.c_scores.items()},
        "platt": list(model.platt),
        "reliability": {f"{s}|{a}": round(v, 4) for (s, a), v in model.reliability.items()},
        "reliability_overall": model.reliability_overall,
        "folds": folds,
        "seed": seed,
        "pick": "rules",
        "tolerance": tolerance,
        "threshold": chosen["threshold"],
        "thresholds": {str(t["tolerance"]): t["threshold"] for t in frozen},
        "trained_on": str(run_dir),
        "split": run_info.get("split"),
        "clusters": run_info.get("clusters"),
        "gold_version": gold_version,
        "inputs": {"features.csv": file_sha256(feats_path), "cells.csv": file_sha256(cells_path)},
        "fusion_engine": __version__,
        "madi_commit": MADI_COMMIT,
    }
    (out / "model.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    metrics = {
        "model_version": meta["model_version"],
        "kind": kind,
        "split": meta["split"],
        "gold_version": gold_version,
        "n_candidates": len(oof),
        "n_companies": int(oof["cluster_id"].nunique()),
        "n_cells": len(cells),
        "candidates": candidates,
        "cells": comparison,
        "headline_tolerance": tolerance,
        "frozen_threshold": chosen,
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float), encoding="utf-8")
    save_plot(rel, out / "reliability.png")
    _log_summary(metrics)
    if use_wandb:
        from .tracking import log_training_run

        config = {
            "model": kind,
            "c": model.c,
            "c_grid_log_loss": meta["c_scores"],
            "folds": folds,
            "seed": seed,
            "tolerance": tolerance,
            "pick": "rules",
            "calibration": "platt",
            "split": meta["split"],
            "clusters": meta["clusters"],
            "gold_version": gold_version,
            "trained_on": run_dir.name,
            "n_boot": n_boot,
            "features": [*NUMERIC, *CATEGORICAL],
            "git_sha": git_sha(),
            "fusion_engine": __version__,
            "madi_commit": MADI_COMMIT,
            "inputs": meta["inputs"],
        }
        metrics["wandb_url"] = log_training_run(
            out,
            {**meta, "git_sha": config["git_sha"]},
            metrics,
            config,
            tags=[kind, str(meta["clusters"]), str(meta["split"])],
        )
        (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float), encoding="utf-8")
    return metrics


def _log_summary(m: dict) -> None:
    c = m["candidates"]["calibrated"]
    log.info(
        "candidates (out-of-fold): ECE %.3f | Brier %.3f | log loss %.3f", c["ece"], c["brier"], c["log_loss"]
    )
    for name in ("agreement_ms2", "calibrated", "rules_pick_calibrated"):
        r = m["cells"][name]
        cov = ", ".join(
            f"{t['tolerance']:.0%}: {t['accepted']} ({t['coverage']:.1%})" for t in r["thresholds"]
        )
        log.info("%-13s accuracy %.3f | auto-accepted at %s", name, r["accuracy"], cov)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--run", required=True, help="validation fusion run folder with features.csv and cells.csv"
    )
    ap.add_argument("--out", default=None, help="output folder (default: <run>/model)")
    ap.add_argument("--model", choices=KINDS, default="logreg", help="gbm is an ablation only")
    ap.add_argument("--folds", type=int, default=N_FOLDS)
    ap.add_argument("--tolerance", type=float, choices=TOLERANCES, default=DEFAULT_TOLERANCE)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument(
        "--bench",
        default=None,
        help=f"MaDI-Bench folder whose value checks are copied into the model folder for fusion-serve; "
        f"given, a missing one stops training (default {DEFAULT_BENCH}, skipped with a warning)",
    )
    ap.add_argument("--n-boot", type=int, default=2000)
    ap.add_argument(
        "--wandb",
        action="store_true",
        help="log the run to Weights & Biases (WANDB_API_KEY, WANDB_ENTITY, WANDB_PROJECT from the environment)",
    )
    return ap.parse_args(argv)


def cli(argv: list[str] | None = None) -> None:
    """Console entry point (`fusion-train`)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    a = parse_args(argv)
    np.seterr(over="ignore")
    train(a.run, a.out, a.model, a.folds, a.tolerance, a.seed, a.n_boot, use_wandb=a.wandb, bench=a.bench)
