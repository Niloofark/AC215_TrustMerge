# TrustMerge API

FastAPI service behind the review application. It reads fused company records produced by
the pipeline, scores every fused value, splits the values into auto-accepted, needs-review,
and unresolved, records reviewer decisions, and exports the consolidated data with provenance.

## Run it

Install just using the [root README setup instructions](../../README.md#run-the-application)
and start Docker with Compose. Run the following recipes from the repository root:

| How | Command | URL |
|---|---|---|
| API and frontend | `just app` | API http://localhost:9000/docs, app http://localhost:3000 |
| API dev shell | `just api-shell`, then `uvicorn_server` inside the container | http://localhost:9000/docs |

Use `just app-logs` to follow the application logs and `just app-down` to stop the
Compose services. The dev shell starts a separate API container on port 9000, so stop
the Compose app before using it. Exit the dev shell with `exit` when finished.

A 39-entity sample of the MaDI-Bench P1 output ships in `sample_data/runs/p1_sample`, so the
API and the app work from a clean clone before any pipeline has run.

### Local API without Docker

Requires Python 3.12 and uv. Starting from the repository root:

```bash
cd containers/api
uv sync
TM_RUNS_DIR=../../data/runs TM_FUSION_DIR=../../data/fusion TM_REVIEWS_DIR=../../data/reviews \
    uv run uvicorn trustmerge_api.main:app --reload --port 9000
```

The API is available at http://localhost:9000/docs. The relative data paths above
assume the working directory is `containers/api`.

## Tests

Requires just, uv, and Python 3.12 on the host. From the repository root:

```bash
just api-test
```

This runs the API test suite with coverage and prints missing lines. The recipe
changes into `containers/api` and uses uv to manage the test dependencies.
Use `just api-install` to install locked dependencies and `just api-check` to run
the same lint, formatting, and test checks as CI. The [root README](../../README.md#development-and-checks)
describes the shared checks and optional Git hooks.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TM_FUSION_DIR` | `/data/fusion` | Folder where the fusion container writes one sub-folder per run |
| `TM_RUNS_DIR` | `/data/runs` | Folder with one sub-folder per imported run, such as stored P1 output |
| `TM_REVIEWS_DIR` | `/data/reviews` | Where reviewer actions are written, one `<run_id>.jsonl` per run |
| `TM_INCLUDE_SAMPLE_RUN` | `true` | Also list the bundled sample run |
| `TM_DEFAULT_THRESHOLD` | `0.75` | Auto-accept threshold when a request does not pass one; fusion runs use the engine's threshold instead |
| `TM_CORS_ORIGINS` | `http://localhost:5173,http://localhost:3000` | Allowed browser origins |
| `TM_SCHEMA_PATH` | bundled MaDI-Bench companies schema | Target schema JSON |

## Run folder contract

This is the interface between the pipeline and the app. Each run is one folder; the run id is the
folder name (letters, digits, `_ . -`). The API lists the folders in `TM_FUSION_DIR`, `TM_RUNS_DIR`,
and the bundled samples. When two folders share a run id, `TM_RUNS_DIR` wins over `TM_FUSION_DIR`,
which wins over the samples, and the API logs a warning (both runs would share one review log).
Every run needs `fused.csv`. The other files depend on who wrote the run.

### Runs from the fusion container

The fusion container writes `data/fusion/<run_id>/` (format in `docs/team_guide.md`). The API lists
such a folder once `fused.csv`, `fusion_decisions.jsonl`, and `manifest.json` exist; the container
writes `manifest.json` last, so a run that is still being written stays hidden. A folder with
`fusion_decisions.jsonl` is read this way:

| File | Required | Content |
|---|---|---|
| `fused.csv` | yes | `_id` (the cluster id) and the target attributes, one row per cluster. |
| `fusion_decisions.jsonl` | yes | One engine decision per cluster and attribute: `confidence`, `confidence_type`, `supporting_sources`, `candidates`, `decision`, and the run's `threshold` and `tolerance`. |
| `candidates.parquet` | yes | One row per cluster, attribute, and source record: `cluster_id, attribute, value, source, record_id`, plus columns the API ignores. Nulls count as missing values. |
| `manifest.json` | yes | `method`, `clusters`, `split`, and `created_utc` give the run's name and description. |
| `metrics.json` | no | `official` holds the benchmark scores of a gold split (`split` is `validation` or `test`). |

The engine's `confidence` and `supporting_sources` replace the API's own confidence and support, so
the evidence text agrees with the number. `confidence_type: "calibrated"` shows as
`confidence_source: "model"`. The run's default threshold is the engine's `threshold`; when it is
null, no threshold met the tolerance and nothing is auto-accepted until the reviewer picks one.
The API applies the engine's rule (confidence at or above the threshold) itself, so with that default
`auto_status` matches the engine's `decision`. One exception: a blank value in `fused.csv` is never
auto-accepted. Every line must carry `threshold` and `tolerance` (one pair for the whole run), and the
fields above must have the types the container writes; otherwise the run is reported as invalid.

### Other runs

Imported pipeline output, such as `just import-p1`, goes in `data/runs/<run_id>/`:

| File | Required | Content |
|---|---|---|
| `fused.csv` | yes | One row per entity. `_id` is the cluster id. One column per target attribute: `name, founded, country, city, industry, assets, revenue, keypeople`. Optional `_fusion_sources` as PyDI writes it. |
| `candidates.csv` | for review | One row per cluster, attribute, and source record: `cluster_id, attribute, record_id, source, value`. Optional `score`: the model's probability that this candidate is correct. |
| `membership.csv` | no | `record_id, source, cluster_id`, the format `madi-score-fusion` takes. |
| `scores.json` | no | The JSON written by `madi-score-fusion`, keyed by split (`validation`, `test`). |
| `run.json` | no | `{"method": ..., "description": ..., "created_at": ...}` shown in the app. |

### Reviews

Run folders are read-only to the API. Reviewer actions go to `TM_REVIEWS_DIR/<run_id>.jsonl`,
so pipeline outputs stay reproducible under DVC and reviewer work is kept separately. Each line follows
the team's review format (`docs/shared_formats/review.schema.json`, schema version 1): `cluster_id`,
`attribute`, `action`, `final_value`, `fusion_chosen_value`, `fusion_decision` (the run's own label at its
default threshold), `reviewer`, `comment`, `seconds_spent` (not recorded yet), and `timestamp`. The format
allows no other fields, so the API derives `cell_id` from cluster and attribute and `decision_id` from the
line number when it reads the log. A line that cannot be read is skipped with a warning, and the
next review starts on a new line.
A review records the fused value it was made against. If a later pipeline run changes that value,
the review is stale: it stays in the history but no longer applies, and the cell returns to the queue.
A run folder with a malformed file is reported as invalid and left out of `/api/runs`; the other runs still load.

`tm-import-pydi` converts PyDI's `fused.csv` plus `debug_fusion.jsonl` into this layout.
The fusion container can call it or write the files directly. From the repo root:
`just import-p1 "/path/to/MaDI-Bench"` imports the P1 stored output as `p1_stored`.
The path is optional when supplied through the `MADI_DIR` environment variable.

## How confidence works in MS2

Runs from the fusion container carry the engine's confidence, described above. For other runs, the API
computes it. Every cell is one fused value: one entity and one attribute. Without model scores, confidence is
the share of sources that agree with the fused value, smoothed so that one source cannot look certain:

```
confidence = (agreeing sources + 1) / (sources with a value + 2)
```

Sources are counted, not records: two DBpedia records in one cluster count as one source.
One source gives 0.67, two of two 0.75, three of three 0.80, one of two 0.50. With the default
threshold of 0.75, a value is auto-accepted only when at least two sources agree and none
disagree. "Agree" follows the MaDI-Bench strict rules for the Companies task: same words for
name, country, and city; within 2 % for assets and revenue; same year for founded; same set of
names for key people; identical industry.

A cell with no value from any source is unresolved. Everything else below the threshold goes to
review. When `candidates.csv` carries a `score` column (MS3 calibrated model), confidence becomes
the highest score among the candidates that agree with the fused value, and the app shows
`confidence_source: "model"`.

P1's own resolver reports confidence 1.0 for most of its choices, including JPMorgan Chase
merged with DBpedia's Chase Aircraft. That is why the API does not reuse it.

## Endpoints

Full schema at `/docs` (Swagger) and `/openapi.json`. The frontend builds its types from a copy in
`containers/frontend/openapi.json`; a test fails when that copy is out of date. After changing a model, run
`just openapi` from the repo root. Every endpoint that classifies cells takes
`threshold` in [0, 1]. Without it, a fusion run uses the engine's threshold and other runs use
`TM_DEFAULT_THRESHOLD`. `/api/runs` reports each run's default as `threshold` (null: nothing is
auto-accepted) and the engine's `engine_tolerance`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness and number of runs |
| GET | `/api/schema` | Target attributes |
| POST | `/api/sources/preview` | Upload a CSV, get column profile and suggested mapping to the target schema |
| GET | `/api/runs` | Runs found on disk |
| GET | `/api/runs/{run_id}` | Counts per status and attribute, sources, benchmark scores |
| GET | `/api/runs/{run_id}/cells` | Review queue. Filters: `status`, `reviewed`, `attribute`, `q`; `sort`, `offset`, `limit` |
| GET | `/api/runs/{run_id}/cells/{cell_id}` | One value with candidate options, evidence, and decision history |
| POST | `/api/runs/{run_id}/decisions` | `{cell_id, action: accept/edit/unresolved, value, reviewer, note}`. Accept takes the fused value or a value some source gives; anything else must be an edit |
| GET | `/api/runs/{run_id}/decisions` | Decision log |
| GET | `/api/runs/{run_id}/records` | Consolidated records with the status of every value |
| GET | `/api/runs/{run_id}/export.csv` | Consolidated CSV with status, confidence, and source records per value. Confidence is blank when a reviewer chose a value other than the fused one. Text that a spreadsheet would run as a formula gets a leading `'` |
| GET | `/api/runs/{run_id}/decisions.jsonl` | Review log download (`<run_id>_reviews.jsonl`, in the review format above) |

Cell details include `final_sources`: distinct source names whose candidate values
agree with the final value, using the attribute's normalization rule. An unnamed
source is identified by its record ID; `[]` means no candidate supports the final
value. CSV `<attr>_sources` columns instead contain the supporting record IDs,
or `reviewer` for an edited value with no source support.

## Code map

| File | Role |
|---|---|
| `src/trustmerge_api/main.py` | Routes and response assembly |
| `src/trustmerge_api/runs.py` | Reads run folders, builds cells, computes confidence, caches runs |
| `src/trustmerge_api/agreement.py` | Per-attribute rules for "same fact" |
| `src/trustmerge_api/review.py` | Three-way status, candidate options, evidence sentence |
| `src/trustmerge_api/decisions.py` | Append-only decision log |
| `src/trustmerge_api/export.py` | Consolidated CSV with provenance |
| `src/trustmerge_api/schema.py` | Target schema and the upload column-mapping suggester |
| `src/trustmerge_api/importers/pydi_debug.py` | PyDI output to run folder |
| `src/trustmerge_api/models.py` | Request and response models (the OpenAPI contract) |
