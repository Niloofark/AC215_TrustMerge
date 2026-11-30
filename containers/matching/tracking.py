"""Weights & Biases logging for the Splink models matching trains (`python cli.py --wandb`).

The model store (cli.py --model-store) is what matching reads back; W&B is the record of each model version: one
artifact per pair of sources (`matching-model-<a>__<b>`), aliased with the model's key, logged only when the pair was
trained in this run (a model loaded from the store was logged when it was trained). Same settings as fusion-train:

    WANDB_API_KEY         the key (secret); locally from the repo's git-ignored .env
    WANDB_API_KEY_SECRET  on Vertex AI: a Secret Manager version name, read as the step's service account when
                          WANDB_API_KEY is unset, e.g. projects/trustmerge/secrets/wandb-api-key/versions/latest
    WANDB_ENTITY          team or user
    WANDB_PROJECT         project, default trustmerge
    WANDB_MODE            optional: offline or disabled (tests)

A W&B failure is logged as a warning and does not stop matching: the models are already in the store.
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

log = logging.getLogger("matching")
DEFAULT_PROJECT = "trustmerge"
# The step's own service-account token, from the metadata server every Google Cloud machine has
METADATA_TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"


def read_secret(name: str, urlopen: Callable[..., Any] = urllib.request.urlopen) -> str:
    """The value of a Secret Manager version, read with the machine's service account (standard library only)."""
    request = urllib.request.Request(METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"})
    with urlopen(request, timeout=10) as response:
        token = json.load(response)["access_token"]
    request = urllib.request.Request(f"https://secretmanager.googleapis.com/v1/{name}:access",
                                     headers={"Authorization": f"Bearer {token}"})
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


def log_trained_models(entries: list[dict[str, Any]], config: dict[str, Any]) -> str | None:
    """Log one W&B run with an artifact per newly trained pair; returns the run URL (None offline or on failure).

    entries: {"pair", "key", "dir" (the store folder with model.json and meta.json), "meta"}."""
    if not entries:
        return None
    try:
        import wandb  # imported here so matching works without W&B unless --wandb is given

        ensure_api_key()
        run = wandb.init(entity=os.environ.get("WANDB_ENTITY") or None,
                         project=os.environ.get("WANDB_PROJECT") or DEFAULT_PROJECT,
                         job_type="matching-train", tags=["matching", "splink"], config=config,
                         dir=os.environ.get("WANDB_DIR") or tempfile.mkdtemp(prefix="wandb-"),
                         reinit="finish_previous")
        try:
            for entry in entries:
                meta = entry["meta"]
                artifact = wandb.Artifact(f"matching-model-{entry['pair']}", type="model",
                                          description="Splink model for one pair of sources (TrustMerge matching)",
                                          metadata=meta)
                for name in ("model.json", "meta.json"):
                    artifact.add_file(str(Path(entry["dir"]) / name))
                run.log_artifact(artifact, aliases=["latest", f"key-{entry['key'][:16]}"])
                run.summary[f"{entry['pair']}/prior"] = meta["info"].get("prior")
                run.summary[f"{entry['pair']}/training_pairs"] = meta["info"].get("training_pairs")
            url = getattr(run, "url", None)
        finally:
            run.finish()
    except Exception as e:  # noqa: BLE001 - tracking must never stop matching
        log.warning("W&B logging failed, models are in the store all the same: %s", e)
        return None
    if url:
        log.info("W&B run: %s", url)
    return url
