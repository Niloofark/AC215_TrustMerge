# ML workflow: the team's containers as Agent Platform pipelines

This folder turns the containers in `containers/` into Kubeflow (KFP v2) pipelines and runs them on Agent
Platform Pipelines (Google renamed Vertex AI to Gemini Enterprise Agent Platform in 2026; the API, the
`google-cloud-aiplatform` and `kfp` SDKs and the console's Pipelines and Training pages work as before).

It is laid out like the course's [`ml-workflow`](https://github.com/dlops-io/ml-workflow) (`src/workflow`):

| File | What it holds |
|---|---|
| `cli.py` | The container components, the pipelines, and one flag per pipeline that compiles it to `compiled/<name>.yaml` and submits it as `tm-train`, with caching off |
| `Dockerfile`, `docker-shell.sh`, `docker-entrypoint.sh` | The image this runs in: Python 3.12, the Google Cloud CLI, `kfp` and `google-cloud-aiplatform` |
| `tests/` | The pipelines compile to the shape Agent Platform runs |

What differs from the course, on purpose:

- The step images are in the project's Artifact Registry (`us-central1-docker.pkg.dev/trustmerge/trustmerge`),
  not Docker Hub, and are named by commit tag, so a pipeline always runs the code of one commit.
  `scripts/deploy.sh` builds and pushes them, instead of a `docker-build-push.sh` in each container.
- There is no step that deploys a model to a Vertex AI endpoint: the API serves the model from its folder.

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
| `--smoke --image <image>` | One step on an existing image: lists `runs/` and writes a file under `pipeline/smoke/` through the `/gcs/` mount. `scripts/deploy.sh pipeline-smoke` runs it on the deployed API image |

Every flag takes `--compile_only`: write the YAML, submit nothing.

## Tests

```bash
cd containers/ml-workflow && uv run --locked pytest -q   # or: scripts/check.sh ml-workflow (in the container)
```
