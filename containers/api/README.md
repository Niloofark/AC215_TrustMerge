# TrustMerge API

FastAPI service behind the review application. It reads fused company records produced by
the pipeline, scores every fused value, splits the values into auto-accepted, needs-review,
and unresolved, records reviewer decisions, and exports the consolidated data with provenance.

## Run it

Start Docker with Compose, then run these from the repository root
([root README](../../README.md#run-the-application)):

| How | Command | URL |
|---|---|---|
| API and frontend | `scripts/app.sh up` | API http://localhost:9000/docs, app http://localhost:3000 |
| API dev shell | `containers/api/docker-shell.sh`, then `uvicorn_server` inside the container | http://localhost:9000/docs |

Use `scripts/app.sh logs` to follow the application logs and `scripts/app.sh down` to stop the
Compose services. The dev shell starts a separate API container on port 9000, so stop
the Compose app before using it. Exit the dev shell with `exit` when finished. The shell also runs the
checks (`pytest`, `ruff check .`); see
[Develop inside a container](../../README.md#develop-inside-a-container).

A 39-entity sample of the MaDI-Bench P1 output ships in `sample_data/runs/p1_sample`, so the
API and the app work from a clean clone before any pipeline has run.

### Local API without Docker

Requires Python 3.12 and uv. Starting from the repository root:

```bash
cd containers/api
uv sync
TM_RUNS_DIR=../../data/runs TM_REVIEWS_DIR=../../data/reviews uv run uvicorn trustmerge_api.main:app --reload --port 9000
```

The API is available at http://localhost:9000/docs. The relative data paths above
assume the working directory is `containers/api`.

## Tests

Requires only Docker. From the repository root:

```bash
scripts/check.sh api
```

This checks the lock file, runs Ruff, and runs unit and integration tests with coverage. Use `scripts/check.sh --suite unit api` for the fast PR check. Inside the API dev shell you can run `pytest tests/unit` or `pytest tests/integration` separately. The latter uses FastAPI's `TestClient`. From the repo root, `scripts/check.sh e2e` starts Compose and runs `tests/system` over real HTTP. [Testing guide](../../docs/testing.md)

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TM_RUNS_DIR` | `/data/runs` | Folder with one sub-folder per fusion run |
| `TM_REVIEWS_DIR` | `/data/reviews` | Where reviewer decisions are written, one `<run_id>.jsonl` per run |
| `TM_INCLUDE_SAMPLE_RUN` | `true` | Also list the bundled sample run |
| `TM_DEFAULT_THRESHOLD` | `0.75` | Auto-accept threshold when a request does not pass one and the run's `run.json` sets none |
| `TM_CORS_ORIGINS` | `http://localhost:5173,http://localhost:3000` | Allowed browser origins |
| `TM_SCHEMA_PATH` | bundled MaDI-Bench companies schema | Target schema JSON |
| `TM_REVIEW_LOG_MAX_BYTES` | no limit | Largest decision log per run, in bytes; a decision that would grow it further gets 507. The public Cloud Run deployment sets 1 MB |
| `TM_LOG_FORMAT` | `text` | `json` writes every log line as a JSON object on standard output, which Cloud Logging reads as a structured entry; the Cloud Run deployment sets it |
| `TM_API_KEY` | unset | When set (not empty), every request except `GET /api/health`, the docs and CORS preflights needs the header `X-API-Key` with exactly this value ([API key](#api-key)). The Cloud Run deployment sets it from Secret Manager. Local runs, Docker Compose and the tests leave it unset, so nothing is checked |

## Jobs (MS4)

The job routes let a person add a source, or one company, to the benchmark from the app. A queue (Redis) holds the
work and the [worker](../worker/README.md) runs it. The API checks and stores the request, then puts one `prepare`
job on the queue. It never runs the pipeline itself.

| Route | What it does |
|---|---|
| `POST /api/jobs/batch` | Queue a job for an uploaded CSV (multipart: `file` and `spec`, the confirmed column mapping and methods as JSON text). 201 for a new job, 200 for a repeat |
| `POST /api/jobs/single` | Queue a job for one company typed in by hand (JSON). The API writes the one-row CSV |
| `GET /api/jobs` | Jobs, newest first (`limit`, `offset`, `state`), with the total that matches |
| `GET /api/jobs/{job_id}` | One job's state, stage and chunk progress. `job_id` is 16 lowercase hex digits; anything else is 422 |
| `POST /api/jobs/{job_id}/retry` | Queue a **new** job from a failed one (copies its `spec.json` and input; `retry_of` names the old job) |
| `GET /api/capabilities` | Whether jobs are on, whether Redis answers, how many workers are alive, the limits, and which methods the worker reported it can run. Never 503 |

The models and the error codes are in `src/trustmerge_api/jobs/models.py`, and the shared formats in
`docs/shared_formats/job_*.schema.json`. The routes are always registered, so `openapi.json` never depends on the
settings. With `TM_JOBS_ENABLED` off every job route except `/api/capabilities` answers 503 `jobs_disabled`.

**Errors.** Every 4xx and 5xx from a job route is `{"detail": {"code", "message", "errors"?}}`, and the checks run in
this order, so a request with two faults gets the first one:

| Status | `detail.code` | When |
|---|---|---|
| 422 | `request_invalid` | The body, form parts or query have the wrong shape (`errors` lists the fields). A multipart body that can't be read is also this |
| 503 | `jobs_disabled` | `TM_JOBS_ENABLED` is off |
| 400 | `idempotency_key_required` | The `Idempotency-Key` header is missing or malformed (the three POST routes) |
| 413 | `file_too_large` | The file is over 25 MB |
| 503 | `queue_unavailable` | Redis does not answer within 1 s |
| 409 | `idempotency_conflict` | The key was used before with a different request. The same request gets 200 and the first job |
| 404 | `job_not_found` | No such job (a retry also gets it when the job's files are gone) |
| 409 | `job_not_failed` | A retry of a job that has not failed |
| 422 | `csv_unreadable`, `csv_empty` | The CSV can't be parsed, or has no data rows |
| 413 | `too_many_rows`, `too_many_columns` | Over `TM_MAX_ROWS` (20,000) or `TM_MAX_COLUMNS` (50) |
| 422 | `spec_invalid` | `spec` is not a valid `JobSpec` |
| 422 | `mapping_unknown_column`, `mapping_duplicate_column`, `mapping_duplicate_target`, `mapping_missing_id`, `mapping_no_attribute` | The column mapping does not fit the CSV |
| 422 | `id_empty`, `id_duplicate` | A row has no ID, or two rows share one (after the `<source>:` prefix the worker adds) |
| 409 | `source_name_taken` | The source name is a benchmark source (`TM_BASELINE_SOURCES`) or `schema_mapping` |
| 422 | `method_combination_unsupported` | Jev matching with calibrated fusion |
| 503 | `method_unavailable` | A chosen method is not available in `/api/capabilities` (this includes no worker running), or a job that uses Jev has more than `TM_JEV_MAX_ROWS` rows |

**Idempotency.** The browser sends one `Idempotency-Key` per click. The API hashes the request (the file bytes and the
`spec` text as received, the single entry's JSON, or the job id for a retry) and looks the key up. The same key and
hash return the first job (200); the same key with another hash is 409. A new job is made in one Redis script that sets
the key only if nobody has it, and creates the job record in the same step, so 16 simultaneous requests make one job.
The files are written to `data/jobs/.tmp-<job_id>/` and renamed to `data/jobs/<job_id>/`; if the write fails, the key
and the record are removed. A repeat waits for that rename before it returns the job. If the first writer fails, a
waiting request can make a clean replacement instead of returning a job that is about to disappear. Concurrent retries
with different keys all bind their key and request hash to the one retry child, so reusing any of those keys for another
parent is 409. A repeat that finds a `queued` job that was never put on the queue (the first request died after writing
it) queues its `prepare` once. A repeat of a job that has started only returns it.

| Variable | Default | Meaning |
|---|---|---|
| `TM_JOBS_ENABLED` | `false` | `true` turns the job routes on; off, they answer 503. Compose sets it to `true` (`TM_JOBS_ENABLED=false scripts/app.sh up` turns it off) |
| `TM_REDIS_URL` | `redis://localhost:6379/0` | The job queue's Redis. Compose sets `redis://redis:6379/0`. The API connects on first use with a 1 s timeout, so it starts without Redis |
| `TM_JOBS_DIR` | `/data/jobs` | Folder with one sub-folder per job |
| `TM_APP_RUNS_DIR` | `/data/app_runs` | Where the worker publishes finished app runs. The API lists it as a third run folder: samples, then app runs, then `TM_RUNS_DIR`, and a later folder wins when a run ID repeats |
| `TM_MAX_ROWS` | `20000` | Most rows in an uploaded CSV |
| `TM_MAX_COLUMNS` | `50` | Most columns in an uploaded CSV |
| `TM_JEV_MAX_ROWS` | `2000` | Most rows in a job that uses Jev (it keeps a job inside its budget) |
| `TM_BASELINE_SOURCES` | `forbes,dbpedia,fullcontact` | Benchmark source names that a new source cannot take |

The upload size limit is fixed at 25 MiB (`MAX_UPLOAD_BYTES`); the review app's nginx also caps a body at 26 MB.

The job tests start a real `redis-server` (installed in the dev image) on a free port, so `scripts/check.sh api` needs
nothing else.

## Pasted text (MS4)

`POST /api/extract` reads one pasted company description and returns suggested form values with quotes from that text.
For assets and revenue, the API checks nearby currency and scale text and common standalone report notes. If the
amount is unclear, it keeps the quote and leaves `number` empty. A person can verify the amount and enter it.
It is off by default. Local runs keep the existing readable Google service-account file mode:

`TM_EXTRACT_ENABLED=true TM_EXTRACT_KEY_FILE="$GOOGLE_APPLICATION_CREDENTIALS" scripts/app.sh up`

The API sends the pasted text to Google Vertex AI. The Compose API user is UID 1000, so a key file it cannot read
keeps extraction unavailable. The worker never receives this key. `GET /api/capabilities` reports whether extraction
is available. On Cloud Run, set `TM_EXTRACT_AUTH=adc` to use its service identity through Application Default
Credentials instead of a key file. In ADC mode, `available: true` means extraction is enabled and configured to ask
Google for runtime credentials. It does not test credentials or Vertex permissions. A missing identity or permission
still makes the extraction request fail safely. `GET /api/runs/{run_id}/entity?record_id=...` returns one entity and
its candidates.

| Variable | Default | Meaning |
|---|---|---|
| `TM_EXTRACT_ENABLED` | `false` | Turns pasted-text reading on |
| `TM_EXTRACT_AUTH` | `file` | `file` requires the existing readable service-account file. `adc` uses Application Default Credentials, such as the Cloud Run service identity, without a key file |
| `TM_EXTRACT_MODEL` | `gemini-3.8-flash` | Vertex model id |
| `TM_EXTRACT_PROJECT` | `trustmerge` | Vertex project |
| `TM_EXTRACT_LOCATION` | `global` | Vertex location |
| `TM_EXTRACT_PER_MINUTE` | `10` | Calls allowed per API process per minute |
| `TM_EXTRACT_TIMEOUT_S` | `30` | One Vertex call timeout in seconds |
| `TM_EXTRACT_THINKING` | `LOW` | `LOW`, `MEDIUM`, `HIGH`, or empty to omit thinking |

## Run folder contract

This is the interface between the pipeline and the app. The fusion step writes one folder per
run under `data/runs/<run_id>/`. The run id is the folder name (letters, digits, `_ . -`).

| File | Required | Content |
|---|---|---|
| `fused.csv` | yes | One row per entity. `_id` is the cluster id. One column per target attribute: `name, founded, country, city, industry, assets, revenue, keypeople`. Optional `_fusion_sources` as PyDI writes it. |
| `candidates.csv` | for review | One row per cluster, attribute, and source record: `cluster_id, attribute, record_id, source, value`. Optional `score`: the model's probability that this candidate is correct. Optional `fusion_value`: the value fusion compared, when `value` is the source's own label. |
| `membership.csv` | no | `record_id, source, cluster_id`, the format `madi-score-fusion` takes. |
| `scores.json` | no | The JSON written by `madi-score-fusion`, keyed by split (`validation`, `test`). |
| `run.json` | no | `{"method": ..., "description": ..., "created_at": ...}` shown in the app. Optional `threshold`, the run's default auto-accept threshold, used when a request passes none: fusion writes the threshold its decisions used, with `tolerance` and, for calibrated runs, `model_version`. `null` means fusion accepted nothing at that tolerance, so the app also accepts nothing by default (shown as 1.0); without the key (older runs) the server default `TM_DEFAULT_THRESHOLD` applies. A `threshold` that is not a number from 0 to 1 or `null` makes the run invalid. A run made by the upload pipeline also has `added_source` (the source it added), `started_from` (`app` or `terminal`) and `added_source_columns` (`[{"name", "attribute"}]`, that source's columns and the attribute each was mapped to): the API passes them on (`added_source` and `started_from` on every run, `columns` on that source in the run summary), dropping any malformed value without making the run invalid. Fusion's `matching_pairs` is not read. |

Other files in a run folder are ignored, such as the fusion container's `fusion_decisions.jsonl`,
`metrics.json`, and `manifest.json`.

Run folders are read-only to the API. Reviewer decisions go to `TM_REVIEWS_DIR/<run_id>.jsonl`,
so pipeline outputs stay reproducible under DVC and reviewer work is kept separately. Each line
follows the team's review format (`docs/shared_formats/review.schema.json`, schema version 1):
`cluster_id`, `attribute`, `action`, `final_value`, `fusion_chosen_value`, `fusion_decision` (the
run's own label at the default threshold), `reviewer`, `comment`, `seconds_spent` (not recorded
yet), and `timestamp`. The format allows no other fields, so the API derives `cell_id` from cluster
and attribute and `decision_id` from the line number when it reads the log. A line that cannot be
read is skipped with a warning, and the next decision starts on a new line.
A decision records the fused value it was made against. If a later pipeline run changes that value,
the decision is stale: it stays in the history but no longer applies, and the cell returns to the queue.
A run folder with a malformed file is reported as invalid and left out of `/api/runs`; the other runs still load.

`tm-import-pydi` converts PyDI's `fused.csv` plus `debug_fusion.jsonl` into this layout.
The fusion container can call it or write the files directly. From the repo root:
`scripts/pipeline.sh import-p1 "/path/to/MaDI-Bench"` imports the P1 stored output as `p1_stored`.
The path is optional when supplied through the `MADI_DIR` environment variable.

## How confidence works in MS2

Every cell is one fused value: one entity and one attribute. Without model scores, confidence is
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

Key people need care because fusion combines the names the sources list: for Smiths Group,
DBpedia's Samuel Smith and FullContact's Candace Bradshaw, as in the gold. For provenance, a
combined list credits the sources it combines: a source list counts when every name it lists is in
the value and the counted lists together give every name. This decides the sources of the
combined option (selected, `support` 0, shown as "combines dbpedia, fullcontact" with no share),
`final_sources`, and the export's `keypeople_sources`. It also credits a source whose list is part
of a fused list that another source gives whole. An edit that adds a name no source lists stays
`reviewer`. Confidence keeps exact matching: every source backs a combined
list by construction, so that agreement could not tell a correct union from a wrong match, such
as JPMorgan's founders merged with Chase Aircraft's. Runs from the fusion container get the same
treatment: the API computes their confidence itself. Fusion uses the same formula for its own
decisions, but it compares values by exact normalized text, so the two can differ when the
MaDI-Bench rules treat two spellings as equal (Credit Agricole's name in the
[MS2 evidence run](../../docs/evidence/ms2-run/README.md#confidence-and-the-auto-accept-threshold)).

A cell with no value from any source is unresolved. Everything else below the threshold goes to
review. When `candidates.csv` carries a `score` column (MS3 calibrated model), confidence becomes
the highest score among the candidates that agree with the fused value, and the app shows
`confidence_source: "model"`.

Fusion maps each source's industry label to a GICS industry before it compares values. A broad ("ambiguous")
label is kept as the source wrote it in `value`, so that it does not count as agreement, and the GICS name fusion
compared goes in `fusion_value`. The API follows that: support and agreement confidence compare `value`, so a
broad label is no agreement. When a row has a non-empty `fusion_value`, the API also uses it to show and credit
the source behind the mapped value (the options, `final_sources`, the export's `industry_sources`, and what
accept takes), and for the model score: the highest `score` among the candidates whose `fusion_value` agrees
with the fused value, including that broad label, which the model scored. The evidence says so ("dbpedia's
label 'Telecommunication' is broad; fusion maps it to this industry, so it doesn't count as agreement"). An
option's `support` and `share` count only the sources that state the value as it is, so a broad label's option
has support 0 and lists its source (like a combined key-people list, which clients show without a share).
`candidates[].value` stays the source's own label. A run without the column, and a row with an empty one, behave
as before. Accept takes the fused value or a compared value; a source's own label that maps elsewhere is
refused with a 422 and goes through `edit`.

P1's own resolver reports confidence 1.0 for most of its choices, including JPMorgan Chase
merged with DBpedia's Chase Aircraft. That is why the API does not reuse it.

## Endpoints

Full schema at `/docs` (Swagger) and `/openapi.json`. The frontend builds its types from a copy in
`containers/frontend/openapi.json`; a test fails when that copy is out of date. After changing a model, run
`scripts/openapi.sh` from the repo root. Every endpoint that classifies cells takes
`threshold` in [0, 1].

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness and number of runs |
| GET | `/api/metrics` | Requests since the process started: count, server errors, and p50/p95/max latency per method and route (methods other than GET, HEAD, POST, PUT, PATCH, DELETE, and OPTIONS count as `OTHER`); responses per status; reviewer decisions per action |
| GET | `/api/schema` | Target attributes |
| POST | `/api/sources/preview` | Upload a CSV, get column profile and suggested mapping to the target schema (same 25 MB, row and column limits as a batch job) |
| GET | `/api/runs` | Runs found on disk, each with `added_source` and `started_from` when the upload pipeline made it |
| GET | `/api/runs/{run_id}` | Counts per status and attribute, sources (the source an upload run added with its `columns`), benchmark scores |
| GET | `/api/runs/{run_id}/cells` | Review queue. Filters: `status`, `reviewed`, `attribute`, `q`; `sort`, `offset`, `limit` |
| GET | `/api/runs/{run_id}/cells/{cell_id}` | One value with candidate options, evidence, and decision history |
| POST | `/api/runs/{run_id}/decisions` | `{cell_id, action: accept/edit/unresolved, value, reviewer, note}`. Accept takes the fused value or a value some source gives (for a mapped industry, the value fusion compared); anything else must be an edit |
| GET | `/api/runs/{run_id}/decisions` | Decision log |
| GET | `/api/runs/{run_id}/records` | Consolidated records with the status of every value |
| GET | `/api/runs/{run_id}/entity` | One entity by `record_id`, with each candidate and conflict state |
| POST | `/api/extract` | Read pasted company text into quoted, reviewable form values |
| GET | `/api/runs/{run_id}/export.csv` | Consolidated CSV with status, confidence, and source records per value. Confidence is blank when a reviewer chose a value other than the fused one. Text that a spreadsheet would run as a formula gets a leading `'` |
| GET | `/api/runs/{run_id}/decisions.jsonl` | Decision log download (`<run_id>_reviews.jsonl`, in the review format above) |

### API key

With `TM_API_KEY` set, a request must carry the header `X-API-Key` with exactly that value, compared in constant
time, or the API answers HTTP 401 with `{"detail": "Missing or wrong API key (X-API-Key)."}` and the header
`WWW-Authenticate: APIKey`; a missing and a wrong key get the same answer. These need no key: `GET /api/health`,
FastAPI's docs (`/docs`, `/docs/oauth2-redirect`, `/redoc`, `/openapi.json`), and CORS preflights (`OPTIONS`).
The check (`auth.py`, `ApiKeyMiddleware`) runs before routing, so a refused request never reaches a route or reads
its body, and it sits inside the request log, so a refusal is logged like any other 4xx: status 401, level
`WARNING`, route `unauthorized`. The key is never logged, returned or shown in the settings' `repr`. In `/docs`,
the **Authorize** button takes the key; the OpenAPI document declares the header as an `apiKey` security scheme on
every endpoint except `/api/health`, whether or not a key is set, so `containers/frontend/openapi.json` does not
depend on the environment. On Cloud Run the key is the Secret Manager secret `trustmerge-api-key`, which the
review app's nginx also reads and sends ([API key](../../README.md#api-key) in the root README). It stays with
the app's server and the team; callers who do not have it use the review app's `/api/` path, where nginx adds it.

```bash
# the deployed API through the review app: no key needed
curl -s https://trustmerge-app-587577989771.us-central1.run.app/api/runs
# a direct call to the API (a local run with TM_API_KEY set, or the team's call to the deployed one)
curl -s -H "X-API-Key: $TM_API_KEY" https://<service URL>/api/runs
```

Every response carries an `X-Request-ID` header: the client's own, when it sent a plausible one (up to 128
letters, digits, and `._:-`), or a new ID. With `TM_LOG_FORMAT=json`, each request writes one log line (logger
`trustmerge.api.request`) with that ID, the route, the run ID, the status, and the latency in milliseconds;
failures log as warnings (4xx) or errors (5xx, with the stack trace). In the default text mode, uvicorn's
access log is the only line per request, and an unhandled error's stack trace goes to uvicorn's error log on
standard error.

Cell details include `final_sources`: distinct source names whose candidate values
agree with the final value, using the attribute's normalization rule. An unnamed
source is identified by its record ID; `[]` means no candidate supports the final
value. CSV `<attr>_sources` columns instead contain the supporting record IDs,
or `reviewer` for an edited value with no source support.

## Code map

| File | Role |
|---|---|
| `src/trustmerge_api/main.py` | Routes and response assembly |
| `src/trustmerge_api/jobs/routes.py` | The job routes, the create-or-replay flow and `/api/capabilities` |
| `src/trustmerge_api/jobs/browser.py` | First-party browser identity: the session cookie, origin check, and the cloud no-store middleware |
| `src/trustmerge_api/jobs/store.py` | The job records in Redis (one Lua script creates the key and the job together) and the job folder |
| `src/trustmerge_api/jobs/queue.py` | The lazy Redis client, the RQ `prepare` enqueue call and the worker's capability report |
| `src/trustmerge_api/jobs/validate.py` | CSV, mapping, source name and method checks, each with its error code |
| `src/trustmerge_api/runs.py` | Reads run folders, builds cells, computes confidence, caches runs |
| `src/trustmerge_api/agreement.py` | Per-attribute rules for "same fact" |
| `src/trustmerge_api/review.py` | Three-way status, candidate options, evidence sentence |
| `src/trustmerge_api/reviews.py` | Append-only reviewer log in the team's review format |
| `src/trustmerge_api/export.py` | Consolidated CSV with provenance |
| `src/trustmerge_api/schema.py` | Target schema and the upload column-mapping suggester |
| `src/trustmerge_api/importers/pydi_debug.py` | PyDI output to run folder |
| `src/trustmerge_api/models.py` | Request and response models (the OpenAPI contract) |
| `src/trustmerge_api/observability.py` | Request log lines, JSON log format, and the counts behind `/api/metrics` |

### Public browser jobs service

The public jobs service identifies its callers by browser, not by a Google login. On the
first `GET /api/capabilities` the API sets an opaque, first-party session cookie
`__Host-tm-job-session` (Secure, HttpOnly, SameSite=Strict, Path=/, no Domain, a 30-day
max-age). A job belongs to that browser: the API stores only the SHA-256 digest of the
cookie's token as the job's owner, so the token itself never appears in JSON, logs, URLs
or Firestore. The frontend already fetches capabilities before every submit, so the
cookie exists before the first job, and a successful submit refreshes it.

There is no sign-in path. A request without a cookie gets an empty jobs list and a 404
for a job status. Unsafe requests (POST, PUT, PATCH, DELETE) must carry an `Origin`
header matching one of the configured HTTPS origins, or the API answers
`origin_forbidden`. Private cloud answers carry `Cache-Control: no-store`.

Leave the cloud settings unset on the public review app and the private MCP service. The
browser rollout is gated by the cloud settings below and the exact HTTPS origin in
`TM_CLOUD_TRUSTED_ORIGINS`.

### On-demand job submissions

The public service selects Firestore and private Cloud Storage by setting
`TM_CLOUD_PROJECT`. Set `TM_JOBS_ENABLED=true`, `TM_CLOUD_DATABASE` and
`TM_CLOUD_BUCKET`. For dispatch, set either `TM_CLOUD_JOB_NAME` (the full regional
Cloud Run resource name, matching `TM_CLOUD_JOB_REGION`) or `TM_K8S_JOB_TEMPLATE`.
Set an explicit UTC `TM_DEMO_ENDS_AT` and the exact HTTPS form
origin in `TM_CLOUD_TRUSTED_ORIGINS`. The public review service leaves the cloud-job
settings unset.

On GKE, set `TM_K8S_JOB_TEMPLATE` instead of `TM_CLOUD_JOB_NAME`. It is the path
to a `batch/v1` Job manifest in JSON. The apps stack renders it into the
`ms4-worker-job` ConfigMap. `TM_K8S_JOB_NAMESPACE` names the namespace the Jobs
go to, such as `ms4-jobs`. Setting both `TM_K8S_JOB_TEMPLATE` and
`TM_CLOUD_JOB_NAME` is a configuration error.

The API checks the template at startup and refuses to start if it is wrong. The
template needs:

- an empty `metadata.name`;
- `metadata.namespace` either unset or equal to `TM_K8S_JOB_NAMESPACE`;
- `spec.backoffLimit` set to the integer `0`;
- `spec.parallelism` and `spec.completions` either unset or the integer `1`;
- `spec.template.spec.restartPolicy` set to `Never`;
- exactly one container, without `TM_CLOUD_JOB_ID` in its env.

A rendered sample Job must also pass the Kubernetes SDK's `V1Job` model check. The
SDK runs the same check before every create, after the launch is charged. The
deployed template sets `ttlSecondsAfterFinished: 3600`, so finished Jobs leave
the namespace's 30-Job quota within an hour. Their logs stay in Cloud Logging.
`tests/fixtures/k8s/worker-job.json` is a rendered copy for the tests.

For each launch the API creates the Job `ms4-<job_id>-<attempt>` with the pod's
in-cluster credentials. The `jobs-web` service account needs only the
`job-dispatcher` Role in the Jobs namespace, which grants `create` and `get` on
`batch/jobs`. That Role comes from the cluster stack (PR #102).

The API imports the Kubernetes SDK only in Kubernetes mode, at startup, when it
checks the template. Redis and Cloud Run modes never import it. The API loads
the in-cluster credentials and builds the client on the first launch, so the
template check runs without a cluster. The unit tests import the SDK directly. A
missing in-cluster config therefore shows up on the first submission, not when
the pod starts.

| Reply | Outcome | Launch budget |
|---|---|---|
| 201, or 409 `AlreadyExists` for this attempt's Job | confirmed | stays charged |
| 400, 403, 404, 422, 429; no in-cluster config; a body the SDK model rejects | refused | refunded once |
| 401, 5xx, timeout, TLS or connection error; other 409s | unknown | charged until the 12-minute check |

A refusal still answers the browser with 503 `queue_unavailable`, the same as
any backend outage. Then the same request can be sent again at once.

Troubleshooting:

- **Every submission answers 503, and the log says "Kubernetes refused a Job
  (HTTP 403)".** Either `jobs-web` lacks `create` on Jobs in the namespace, or
  the namespace's ResourceQuota is used up. Kubernetes answers 403 `exceeded
  quota` even when RBAC is valid, for example when 30 Jobs exist and none has
  reached its TTL yet. Check RBAC with
  `kubectl auth can-i create jobs.batch -n ms4-jobs --as system:serviceaccount:trustmerge:jobs-web`.
  Also check the RoleBinding and `TM_K8S_JOB_NAMESPACE`. Check the quota with
  `kubectl describe quota -n ms4-jobs`.
- **Every submission answers 503, and the log says "in-cluster credentials are
  not available".** The pod has no service-account token. This is a
  `ConfigException`; check `automountServiceAccountToken` on `jobs-web` and the
  `KUBERNETES_SERVICE_HOST` env.

In both cases each attempt is refunded, so the retries use no launch budget. The
503s continue until the cluster setting is fixed or finished Jobs free quota.

One company and CSV submissions use the same job routes and idempotency keys as
Compose. Only the browser that submitted a job can list or poll it. Splink and
tuned fusion are available. `TM_CLOUD_MAX_EXECUTIONS` sets two limits, both
at most 30. The first counts accepted jobs. The second counts confirmed launches
and attempts whose outcome is still unknown. Once Firestore records a definite
Cloud Run refusal, the API returns that slot and the user can retry immediately.
If the API loses the launch reply or cannot record the refusal, it keeps the
slot reserved. The form keeps the same key. After twelve minutes the owner can
retry an unclaimed job within the remaining budget.

Reading a job never starts a worker. If its lease expires, the next owner status
read marks it failed. A queued job without a worker fails after an hour.
Cloud mode hides the Retry button on failed jobs. A matching submission can
still be read after the demo closes until its original retention deadline.

To test recovery after a lost upload response, start the local Firestore and
Storage emulators. Set `FIRESTORE_EMULATOR_HOST` and `STORAGE_EMULATOR_HOST` to
their loopback addresses. In the API container environment run
`pytest tests/integration/test_cloud_submissions_emulators.py`. This test uses
anonymous emulator credentials and a fake dispatcher. The Firestore emulator
1.23.0 from the Cloud SDK needs Java 25.
