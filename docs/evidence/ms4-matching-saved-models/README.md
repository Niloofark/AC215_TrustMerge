# Milestone 4: matching saves its models

Matching used to train a Splink model for every pair of sources on every run. Now each pair's model is saved and
reused while its inputs are unchanged, new models are logged to W&B, and the pairs that still train run at once on a
bigger Vertex AI step. The output files are unchanged. Details: [matching README](../../../containers/matching/README.md#saved-models).

**What changed**

- **Saved models (`--model-store DIR`).** Models are saved in `DIR/<a>__<b>/<key>/`; the key is a sha256 of
  everything training depends on (the sources, the schema, the settings, the Splink and DuckDB versions,
  `MODEL_FORMAT`). When a key matches, the pair is loaded instead of trained, with byte-identical output. A new or
  changed source trains only its own pairs; `--retrain` trains all of them. A damaged model is trained again, and a
  store that can't be written logs `NOT SAVED` without stopping the run.
- **W&B (`--wandb`).** Each newly trained pair is logged as the artifact `matching-model-<a>__<b>`, with the key read
  from Secret Manager the same way fusion reads it.
- **Parallel training (`--workers 0`).** Pairs train at the same time, at most one per CPU and one per 8 GiB of
  memory. The results are identical to training them one at a time.
- **Vertex AI.** The Matching step in both pipelines gets 16 CPUs and 32 GB (was 4 and 16) and uses
  `gs://trustmerge-models/matching`. It runs as `tm-train`, so no new account or grants are needed.
- **Compose.** Models are saved in `data/matching-models`; pairs still train one at a time, so 12 GB is enough.

**Time saved**

| Run | Before | Now |
|---|---|---|
| Benchmark, models saved | ~50 s | ~6 s |
| New source of ~300 rows | ~68 s (6 pairs trained) | ~15 s (3 trained) |
| First run or `--retrain` | 3 pairs one after another, 4 CPUs | 3 at once, 16 CPUs (est. 3 to 4x faster) |

Measured locally on 4 cores, except the estimate. On Vertex AI, each step's machine startup is now most of
Matching's time.

**Run it**

```bash
scripts/deploy.sh pipelines && scripts/deploy.sh train      # or locally: scripts/pipeline.sh match
```

The Matching log shows `saved its model` on the first run and `loaded the saved model` after.

**Tests:** `containers/matching/tests/test_model_store.py`, `tests/test_workers.py` and two tests in `ml-workflow`.
All 119 matching tests pass.
