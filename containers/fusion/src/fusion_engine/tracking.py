"""Experiment tracking with Weights & Biases for fusion-train (`--wandb`).

Settings come from the environment (the repo's git-ignored .env, passed in by docker-shell.sh; Secret Manager on
Vertex AI). The API key is never logged or printed.

    WANDB_API_KEY   the key (secret)
    WANDB_API_KEY_SECRET  optional, on Vertex AI: a Secret Manager version name, e.g.
                    projects/trustmerge/secrets/wandb-api-key/versions/latest. When WANDB_API_KEY is unset, the key is
                    read from it when the run starts, as the job's service account (so rotating it needs no rebuild)
    WANDB_ENTITY    team or user, e.g. niloofar_karimi-harvard-university
    WANDB_PROJECT   project, default trustmerge
    WANDB_MODE      optional: offline (log to disk, sync later) or disabled (tests)
    WANDB_DIR       optional: where W&B keeps its local files (default: a temporary folder, so nothing is written
                    into the repo or into data/runs, which DVC tracks)

One run records: the settings (config), the honest out-of-fold scores (summary), the reliability diagram, the
accuracy-coverage curves of MS2 agreement and the model, the model's weights, and the model folder as a versioned
artifact (`confidence-model-<clusters>:vN`), so every fusion run can say which model version it used.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

log = logging.getLogger(__name__)
DEFAULT_PROJECT = "trustmerge"
# The job's own service-account token, from the metadata server every Google Cloud machine has
METADATA_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)


def read_secret(name: str, urlopen: Callable[..., Any] = urllib.request.urlopen) -> str:
    """The value of a Secret Manager version, read with the machine's service account (standard library only)."""
    request = urllib.request.Request(METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"})
    with urlopen(request, timeout=10) as response:
        token = json.load(response)["access_token"]
    request = urllib.request.Request(
        f"https://secretmanager.googleapis.com/v1/{name}:access", headers={"Authorization": f"Bearer {token}"}
    )
    with urlopen(request, timeout=10) as response:
        return base64.b64decode(json.load(response)["payload"]["data"]).decode()


def ensure_api_key(urlopen: Callable[..., Any] = urllib.request.urlopen) -> None:
    """Set WANDB_API_KEY from Secret Manager when it is unset and WANDB_API_KEY_SECRET names a secret version."""
    name = os.environ.get("WANDB_API_KEY_SECRET")
    if os.environ.get("WANDB_API_KEY") or not name:
        return
    try:
        os.environ["WANDB_API_KEY"] = read_secret(name, urlopen=urlopen)
    except urllib.error.HTTPError as e:
        # The error names the secret, never its value
        raise RuntimeError(f"could not read the W&B key from {name}: HTTP {e.code}") from None
    log.info("W&B key read from Secret Manager (%s)", name)


def log_training_run(out: Path, meta: dict, metrics: dict, config: dict, tags: list[str]) -> str | None:
    """Log one fusion-train run; returns the run URL (None in offline or disabled mode)."""
    import wandb  # imported here so the rest of the container works without it

    ensure_api_key()
    run = wandb.init(
        entity=os.environ.get("WANDB_ENTITY") or None,
        project=os.environ.get("WANDB_PROJECT") or DEFAULT_PROJECT,
        name=meta["model_version"],
        job_type="train",
        tags=tags,
        config=config,
        dir=os.environ.get("WANDB_DIR") or tempfile.mkdtemp(prefix="wandb-"),
        reinit="finish_previous",
    )
    try:
        run.summary.update(_summary(metrics))
        _log_charts(run, out)
        artifact = wandb.Artifact(
            f"confidence-model-{meta.get('clusters') or 'unknown'}",
            type="model",
            description="Calibrated confidence model (fusion-train)",
            metadata=_meta(meta),
        )
        for name in (
            "model.joblib",
            "model.json",
            "tuned_rules.json",
            "metrics.json",
            "coefficients.csv",
            "reliability.csv",
        ):
            if (out / name).is_file():
                artifact.add_file(str(out / name))
        run.log_artifact(artifact)
        url = getattr(run, "url", None)
    finally:
        run.finish()
    if url:
        log.info("W&B run: %s", url)
    return url


def _summary(m: dict) -> dict:
    """Flat numbers for the W&B summary (shown in the runs table and comparable across runs)."""
    out = {"n_candidates": m["n_candidates"], "n_companies": m["n_companies"], "n_cells": m["n_cells"]}
    for kind, s in m["candidates"].items():
        for key in ("ece", "brier", "log_loss"):
            out[f"candidates/{kind}/{key}"] = s[key]
    for method, r in m["cells"].items():
        out[f"cells/{method}/accuracy"] = r["accuracy"]
        for t in r["thresholds"]:
            tol = f"{round(100 * t['tolerance'])}pct"
            out[f"cells/{method}/accepted_at_{tol}"] = t["accepted"]
            out[f"cells/{method}/coverage_at_{tol}"] = t["coverage"]
            if t["threshold"] is not None:
                out[f"cells/{method}/threshold_at_{tol}"] = t["threshold"]
    frozen = m.get("frozen_threshold") or {}
    out["frozen/tolerance"] = frozen.get("tolerance")
    out["frozen/threshold"] = frozen.get("threshold")
    out["frozen/accepted"] = frozen.get("accepted")
    return out


def _log_charts(run, out: Path) -> None:
    import wandb

    rel = pd.read_csv(out / "reliability.csv")
    rel_table = wandb.Table(dataframe=rel[["mean_predicted", "fraction_correct", "count"]])
    run.log(
        {
            "reliability_diagram": wandb.plot.scatter(
                rel_table, "mean_predicted", "fraction_correct", title="Reliability (out-of-fold, candidates)"
            )
        }
    )
    curves = []
    for name, file in [
        ("MS2 agreement", None),
        ("model (rules pick)", "curve_rules_pick.csv"),
        ("model (model picks)", "curve.csv"),
    ]:
        if file and (out / file).is_file():
            c = pd.read_csv(out / file)
            curves.append(c.assign(method=name))
    cells = out / "oof_cells.csv"
    if cells.is_file():
        from .agreement import accuracy_coverage_curve

        cc = pd.read_csv(cells)
        cc["correct"] = cc["correct"].astype(bool)
        curves.append(accuracy_coverage_curve(cc, "confidence", "correct").assign(method="MS2 agreement"))
    if curves:
        table = pd.concat(curves, ignore_index=True)[
            ["method", "coverage", "accuracy", "error_ucb", "threshold"]
        ]
        run.log({"accuracy_coverage": wandb.Table(dataframe=table)})
    if (out / "coefficients.csv").is_file():
        coefs = pd.read_csv(out / "coefficients.csv").head(20)
        run.log(
            {
                "weights": wandb.plot.bar(
                    wandb.Table(dataframe=coefs),
                    "input",
                    "weight",
                    title="Model weights (top 20, standardized clues)",
                )
            }
        )


def _meta(meta: dict) -> dict:
    keep = (
        "model_version",
        "kind",
        "c",
        "platt",
        "pick",
        "tolerance",
        "threshold",
        "thresholds",
        "trained_on",
        "split",
        "clusters",
        "gold_version",
        "inputs",
        "fusion_engine",
        "madi_commit",
        "git_sha",
    )
    return {k: meta[k] for k in keep if k in meta}
