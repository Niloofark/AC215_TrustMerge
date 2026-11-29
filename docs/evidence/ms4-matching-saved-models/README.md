# Milestone 4: matching saves its models and trains in parallel

Before Milestone 4, matching trained a Splink model for every pair of sources on every run, so each run, including
an upload of a few hundred rows, spent most of its time on the same three benchmark pairs. Now each pair's trained
model is saved and reused while its inputs are unchanged, logged to W&B like the fusion model, and the pairs that do
have to train run at once on a larger Vertex AI step. The output files are unchanged. Details are in the
[matching README](../../../containers/matching/README.md#saved-models).

## What changed

**Saved models** (`containers/matching/cli.py`, `--model-store DIR`)

- Each pair's model is saved in `DIR/<a>__<b>/<key>/` as `model.json` and `meta.json` (written last, so a half
  written save is never used). The key is the sha256 of everything training depends on: both sources' normalized
  files, the schema, the training settings, the Splink and DuckDB versions and `MODEL_FORMAT`.
- When the store has a model for that key, the pair is scored with it and not trained: about 6 s instead of 50 on the
  benchmark, with byte-identical `candidates.csv`, `pairs.csv`, `membership.csv` and `metrics.json`.
- Adding a source trains only its own pairs; changing one source retrains only the pairs it is in. `--retrain` trains
  every pair and overwrites its model (it needs `--model-store`).
- A model that is half written, changed after saving, or whose `meta.json` is damaged or incomplete is trained again
  with a warning, never a crash.
- A store the run cannot write to does not stop matching: each pair logs `NOT SAVED` and `score.json` records its
  `save_error`, so a store that never fills is visible.
- `TRAINING_CODE_SHA256` pins the source of the code a model depends on (preparing records, the comparisons and their
  settings, training). A test fails when that code changes, so the author decides whether to raise `MODEL_FORMAT`,
  which retires the saved models, without a comment edit retraining every pair.

**W&B** (`containers/matching/tracking.py`, `--wandb`)

- Each newly trained pair is logged to the W&B project `trustmerge` as the artifact `matching-model-<a>__<b>`, aliased
  `latest` and `key-<first 16 characters of the key>`, with its training info (prior, training pairs) in the run
  summary. Models loaded from the store were logged when they were trained.
- The key is read from Secret Manager (`wandb-api-key`) the same way the fusion training job reads it. A W&B failure
  only logs a warning: the models are already in the store.

**Parallel training** (`--workers N`)

- Up to N pairs train at once, each in its own process with its own DuckDB. `0` means one per pair to train, at most
  one per CPU and one per 8 GiB of the container's memory (a large pair peaks at about 8 GiB), which is 3 on the
  Vertex step. The models and every output file are the same as training one pair at a time.

**Vertex AI pipelines** (`containers/ml-workflow/cli.py`)

- The Matching step of both the training and the upload pipeline gets 16 CPUs and 32 GB (was 4 and 16), and runs with
  `--model-store gs://trustmerge-models/matching --wandb --workers 0`.
- No new service account or W&B setup: the step runs as `tm-train`, which `scripts/owner-setup.sh` already gives
  `storage.objectAdmin` on `gs://trustmerge-models` and `secretAccessor` on the W&B secret.
- The fusion model the upload pipeline uses (`UPLOAD_MODEL`) is unchanged; a training run writes a new folder and never
  overwrites it.

**Local runs** (`docker-compose.yml`)

- The matching service saves its models in `data/matching-models` and keeps training one pair at a time, so Docker
  Desktop's 12 GB is still enough. To train again: `docker compose run --rm matching cli.py all --model-store
  /data/matching-models --retrain`.

## What it saves

| Run | Before | Now |
|---|---|---|
| Benchmark, models already saved | about 50 s of matching (4 CPUs) | about 6 s: the 3 pairs are loaded |
| A new source of about 300 rows | about 68 s: all 6 pairs trained | about 15 s: the 3 benchmark pairs loaded, only the new source's 3 trained |
| First run, or `--retrain` (all pairs train) | 3 pairs one after another on 4 CPUs | 3 pairs at once on 16 CPUs, roughly 3 to 4 times faster |

The first two rows were measured locally on 4 cores; the third is an estimate from how DuckDB scaled with cores in
those measurements. On Vertex AI each step also spends a few minutes starting its machine, which is now most of an
upload run's Matching time.

## Run it

Locally, through Compose as before (`scripts/pipeline.sh match`), or directly:

```bash
cd containers/matching
uv run python cli.py all --model-store /tmp/matching-models --workers 0   # first run trains and saves
uv run python cli.py all --model-store /tmp/matching-models               # second run loads every pair
```

On Vertex AI, build the images and run the training pipeline, or only its first two steps:

```bash
scripts/deploy.sh pipelines
scripts/deploy.sh train                                                  # the whole training pipeline
containers/ml-workflow/docker-shell.sh python cli.py --ingestion          # or only ingestion, then
containers/ml-workflow/docker-shell.sh python cli.py --matching --work_id train-<stamp>   # only matching
```

The Matching step's log shows `saved its model` for each pair on the first run and `loaded the saved model` after.

## Tests

`containers/matching/tests/test_model_store.py` and `tests/test_workers.py`, plus two tests in
`containers/ml-workflow/tests/test_cli.py`. They check that a store changes no output, that a second run trains
nothing, what `--retrain`, a changed source and a new source train, that damaged models are trained again, that the
key follows the inputs and not the cutoff, that W&B logs only newly trained models and its failure doesn't stop
matching, that a read-only store is reported, that parallel training writes the same files, how `--workers 0` is
capped by CPUs and memory, and that the training code is pinned. All 119 matching tests pass.
