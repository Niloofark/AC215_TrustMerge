# ML workflow: the team's containers as Agent Platform pipelines

This folder turns the containers in `containers/` into Kubeflow (KFP v2) pipelines and runs them on Agent
Platform Pipelines (Google renamed Vertex AI to Gemini Enterprise Agent Platform in 2026; the API, the
`google-cloud-aiplatform` and `kfp` SDKs and the console's Pipelines and Training pages work as before).

It is laid out like the course's [`ml-workflow`](https://github.com/dlops-io/ml-workflow) (`src/workflow`):

| File | What it holds |
|---|---|
| `cli.py` | The container components, the pipelines, and one flag per pipeline that compiles it to `compiled/<name>.yaml` and submits it as `tm-train`, with caching off |
| `model.py` | The Python component that starts the training as a Vertex AI custom training job and waits for it |
| `promote.py` | The Python component that makes a model the gate accepted the current one (rewrites `gs://trustmerge-models/current.json`) |
| `Dockerfile`, `docker-shell.sh`, `docker-entrypoint.sh` | The image this runs in: Python 3.12, the Google Cloud CLI, `kfp` and `google-cloud-aiplatform` |
| `tests/` | The pipelines compile to the shape Agent Platform runs |

What differs from the course, on purpose:

- The step images are in the project's Artifact Registry (`us-central1-docker.pkg.dev/trustmerge/trustmerge`),
  not Docker Hub, and are named by commit tag, so a pipeline always runs the code of one commit.
  `scripts/deploy.sh` builds and pushes them, instead of a `docker-build-push.sh` in each container.
- There is no step that deploys a model to a Vertex AI endpoint: the API serves the model from its folder. Promote
  plays that part: like the course's cheese-app, which points `models/latest` at a new model, it points
  `gs://trustmerge-models/current.json` at a model the gate accepted.

## Open the shell

```bash
export GOOGLE_APPLICATION_CREDENTIALS=/path/to/trustmerge-key.json   # outside the repo; mounted read-only
containers/ml-workflow/docker-shell.sh                  # a shell in /repo/containers/ml-workflow
containers/ml-workflow/docker-shell.sh python cli.py -h # or one command
```

The shell sets `GCP_PROJECT=trustmerge`, `GCS_BUCKET_NAME=trustmerge-data`,
`GCS_SERVICE_ACCOUNT=tm-train@trustmerge.iam.gserviceaccount.com` and `GCP_REGION=us-central1`, and `IMAGE_TAG`,
the tag of the team's images the pipelines run (the commit, `-dirty` when a container has uncommitted changes).
The permissions come from `scripts/owner-setup.sh`, run once by a project owner (see the root README,
"Run the pipelines on Agent Platform").

## Flags

| Flag | Pipeline |
|---|---|
| `--training_pipeline` | Ingestion → Matching → Fusion (`fusion-run --method tuned --split validation --clusters pipeline`) → Features (`fusion-features`) → Training: a Vertex AI custom training job on the fusion image (`fusion-train --bench <the bucket's benchmark> --wandb`), logged in W&B; the model folder includes `schema/`, so `fusion-serve` can serve it → Gate (`fusion-gate`) → Promote ([below](#validation-gate-and-promote)). Also writes `compiled/training_run.json`: the job ID and the gs:// URLs of the model folder, its `gate.json` and `current.json` |
| `--upload_pipeline --csv FILE --source NAME [--mapping FILE]` | Ingestion → Matching → Fusion (`fusion-run --method calibrated` with the current model: the folder `current.json` names, else `UPLOAD_MODEL`) on the three benchmark sources plus a new one. Checks the name (letters, digits and single underscores, lowercased; not `schema_mapping`), writes the work folder, submits with the run ID `upload-<time>-<id>` (also the Vertex AI job ID), and the run lands in `runs/<run_id>/`. Without `--mapping`, Gemini maps the new source |
| `--local_commands --template FILE --run_id ID --source_name NAME [--started_from terminal]` | Prints the `docker run` commands that rerun a compiled upload pipeline's steps on this machine, with `$LOCAL_GCS` in place of the bucket mount (used by `scripts/deploy.sh local-check`) |
| `--ingestion`, `--matching`, `--fusion`, `--features`, `--training`, `--gate`, `--promote` | One step of the training pipeline as a pipeline of its own, as in the course. Every step but `--ingestion` needs `--work_id train-<stamp>`, the work folder the earlier steps wrote (for `--gate` and `--promote`, the model of that run) |
| `--smoke --image <image>` | One step on an existing image: lists `runs/` and the model folders, and writes a file under `pipeline/smoke/` through the `/gcs/` mount. `scripts/deploy.sh pipeline-smoke` runs it on the deployed API image |

Every flag takes `--compile_only` (write the YAML, submit nothing) and `--tag`, the tag of the team's images
(default `$IMAGE_TAG`).

Two kinds of steps, as in the course: **container components** run the ingestion, matching and fusion images with
`command=[]`, so each image's entrypoint runs the arguments; the **Python component** in `model.py` starts the
training job. The training job runs as `tm-train` on an `n1-standard-4` (CPU) machine and gets the W&B secret's
name (`WANDB_API_KEY_SECRET`), never the key: fusion reads the key from Secret Manager when the job starts.
The Matching step of both pipelines saves its Splink models in `gs://trustmerge-models/matching/` and reuses them
while the sources, schema and settings are unchanged (`--model-store`; see the matching README), so a run trains only
the pairs whose inputs changed. It logs each newly trained model to W&B the same way: it gets the secret's name and
reads the key as `tm-train`. Matching runs on 16 CPUs and 32 GB (`MATCHING_CPU`, `MATCHING_MEMORY`; every other
container step on 4 and 16 GB, ingestion on 2 and 8) and trains the pairs that need it at once (`--workers 0`).

### Work folders

The steps share files through the Cloud Storage mount Agent Platform gives every step and job (`/gcs/<bucket>/`),
not through KFP artifacts. So KFP sees no dependency between them: their order is set with `.after()`, and caching
is off, because a cached step would write nothing.

```
gs://trustmerge-data/bench/madi/...               the benchmark files (uploaded once: scripts/deploy.sh bench)
gs://trustmerge-data/bench/schema_mapping.csv     the saved schema mapping of the three benchmark sources
gs://trustmerge-data/pipeline/train-<stamp>/
    normalized/                                   ingestion's output
    matching/                                     matching's output
    runs/<stamp>_tuned_validation_pipeline/       the tuned fusion run, with features.csv
gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/   the trained model folder, with gate.json after Gate
gs://trustmerge-models/current.json               the model in use, the gate's decision, the commit, the previous one
                                                  (Promote; scripts/deploy.sh promote). None yet: UPLOAD_MODEL is used
gs://trustmerge-models/matching/<a>__<b>/<key>/   matching's saved Splink model of each pair of sources
gs://trustmerge-data/pipeline/upload-<time>-<id>/
    input/data/<source>.csv (+ <source>_metadata.json)   the new source and the benchmark sources it does not replace
    input/schema_mapping.csv                      the benchmark mapping plus the new source's (if given)
    normalized/, matching/                        as above
gs://trustmerge-data/runs/upload-<time>-<id>/     the upload run's fusion run: the deployed API lists it
gs://trustmerge-data/pipeline/templates/<commit>.yaml   the compiled upload pipeline of each pushed commit
gs://trustmerge-data/pipeline_root/               KFP's own run records
```

Upload runs and their work folders (`runs/upload-*`, `pipeline/upload-*`) are deleted after 30 days by a bucket rule.

### From the repo root

`scripts/deploy.sh` wraps these flags, with the images of the current commit:

| Command | What it does |
|---|---|
| `scripts/deploy.sh pipeline-smoke` | `--smoke` on the deployed API image |
| `scripts/deploy.sh bench` | Uploads the benchmark files to `gs://trustmerge-data/bench/` (once) |
| `scripts/deploy.sh pipelines` | Builds and pushes the three images tagged with the commit, and uploads the compiled upload pipeline |
| `scripts/deploy.sh train` | `--training_pipeline` |
| `scripts/deploy.sh current` | Prints `current.json` |
| `scripts/deploy.sh promote <model>` | Makes a model current by hand, without the gate (rollback) |
| `scripts/deploy.sh upload <csv> <source> [<mapping.csv>]` | `--upload_pipeline` |
| `scripts/deploy.sh local-check <run_id>` | Reruns a cloud upload run's steps locally and compares `fused.csv` |

### Validation gate and promote

The training pipeline's last two steps decide whether the model it trained replaces the one in use. The
[Retrain workflow](../../.github/workflows/retrain.yml) runs the pipeline when the code or data it uses changes
([Automatic retraining](../../README.md#automatic-retraining-ms5)).

**Which model is current.** Model folders are never changed after training. `gs://trustmerge-models/current.json`
names the one in use; while there is none (before the first promotion), it is `UPLOAD_MODEL`
(`20261111-051511_tuned_validation_pipeline__logreg`), the model the upload pipeline used before the gate. The steps
that read the current model (the upload pipeline's calibrated fusion, and Gate) start with a short shell prelude,
`RESOLVE_CURRENT` in `cli.py`, that reads `current.json` and puts `/gcs/trustmerge-models/<model>` where the command
has `@CURRENT_MODEL@`. A `current.json` it cannot read, or one naming a folder without `model.json`, stops the step
(exit 2) rather than falling back. So no seeding is needed, and a reader sees the old model or the new one, never a
half-copied folder.

**Gate** is a container step on the fusion image:

```
timeout 3600 fusion-gate --candidate /gcs/trustmerge-models/<stamp>_tuned_validation_pipeline__logreg \
    --current /gcs/trustmerge-models/<current model> \
    --out /gcs/trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/gate.json
```

`fusion-gate` is Niloofar's (`containers/fusion/src/fusion_engine/gate.py`; the checks are in the root README,
[Validation gate](../../README.md#validation-gate-only-models-that-meet-the-thresholds-are-deployed)). The pipeline
uses it like this; `--out` and the `decision` and `reason` fields come with PR #98. Until a commit's `gate.py` has
both, the Retrain workflow trains nothing (`gate_ready` in `scripts/retrain_select.py`), so no paid pipeline runs
only to fail at Gate:

| | |
|---|---|
| `--candidate DIR` | The new model folder from `fusion-train`; the gate reads its `metrics.json` |
| `--current DIR` | The model in use (the folder `current.json` names, else `UPLOAD_MODEL`); the gate reads its `metrics.json` |
| `--out FILE` | Where to write the decision (default `<candidate>/gate.json`), as JSON: `decision` (`"deploy"` or `"reject"`), `reason` (the first failed check, or "not worse than the current model"), `deploy`, `auto_accepts`, the numbers compared (`candidate`, `current`) and every check (`checks`) |
| Rule | `deploy` when the new model passes every check: trained on validation with the same gold version and enough data, ECE at most 0.05, Brier at most the current model's + 0.005, at least as many values auto-accepted at 5%, and a threshold (if any) within the 5% bound. A model with no 5% threshold may deploy, but auto-accepts nothing |
| Exit code | 0 for `deploy`; 1 for `reject` (the step fails and Promote does not run; `gate.json` is written); 2 when a folder or metric is missing (no `gate.json`; the step fails the same way) |

**Promote** (`promote.py`) is a Python component on `python:3.12-slim` with only the standard library. It runs only
after Gate succeeded, and reads `gate.json` again: unless the decision is `deploy` it changes nothing. Otherwise it
rewrites `current.json` in one write, and copies nothing:

```json
{
  "model": "<stamp>_tuned_validation_pipeline__logreg",
  "path": "gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg",
  "gate": {"decision": "deploy", "reason": "..."},
  "commit": "<image tag>",
  "promoted_at": "2026-12-14T09:00:00Z",
  "previous": "20261111-051511_tuned_validation_pipeline__logreg"
}
```

A single object write replaces `current.json` as a whole, so a step that starts during a promotion reads the old
pointer or the new one. A promotion that fails leaves the old pointer.

### Time limit

KFP on Agent Platform has no time limit per task, so every container step runs under `timeout 3600` and the
training job gets `timeout=3600`: a stuck step fails after an hour instead of running on.

## Tests

```bash
cd containers/ml-workflow && uv run --locked pytest -q   # or: scripts/check.sh ml-workflow (in the container)
```
