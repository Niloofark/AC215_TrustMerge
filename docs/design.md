# TrustMerge: application design document (Milestone 4)

TrustMerge merges company records from Forbes, DBpedia and FullContact into one record per company. It gives every
merged value a confidence. Values above a threshold are accepted automatically. A person reviews the rest in a web
app, then exports the result with the source of every value.

This is the design document for [Milestone 4](https://harvard-iacs.github.io/2026-AC215/milestone4/). Its seven
parts follow the course's list, in the course's order:

1. [User Interface Mockups / Wireframes](#1-user-interface-mockups--wireframes)
2. [Solution Architecture](#2-solution-architecture)
3. [Technical Architecture](#3-technical-architecture)
4. [Data Flow Diagram](#4-data-flow-diagram)
5. [Sequence Diagram](#5-sequence-diagram)
6. [API Contract Summary](#6-api-contract-summary)
7. [Code Organization](#7-code-organization)

## What is built and what is in progress

Two status words are used below.

- **Built** means the code is in the repository and its tests run in CI.
- **In progress** means another part of MS4 is building it now. It is described as planned. The release step
  updates these status lines before we submit, and anything that did not land is named as cut in the
  [README](../README.md#milestone-4-deliverables).

| Piece | Status |
|---|---|
| Review app: Sources, Review and Export screens | Built |
| API: 13 endpoints (runs, review queue, decisions, records, exports, CSV preview, health, metrics) | Built |
| Ingestion, matching, fusion and evaluation containers, run from Docker Compose | Built |
| Calibrated confidence model, Cloud Run deployment, Vertex AI pipelines (MS3) | Built |
| CI, lint, unit, integration and system tests, a 50% coverage floor (PR #44) | Built |
| Job queue: Redis, RQ, a worker, uploads split into chunks, six job routes, job screens (MS4 phase B). Tested end to end in Compose by `scripts/check.sh e2e` | Built |
| Matching `merge` step that combines the chunks' matches (MS4 phase B) | Built |
| Jev as a matching and a fusion method (MS4 phase C). The code is merged and tested with fixtures. The end-to-end test against a fake service is not done, and live calls stay off until the team approves the key, the data and the budget | In progress |

## 1. User Interface Mockups / Wireframes

The app has three screens, in a fixed order: **1. Sources**, **2. Review uncertain cases**, **3. Export
consolidated data**. These are the mockup boards for them. The wireframe from MS1 is not in this repository, so the
boards (rendered from the later design in [`TrustMerge.html`](../containers/frontend/design/TrustMerge.html)) are the
earliest design we have. The frontend README lists what changed since, and why
([changes since the MS1 mock-up](../containers/frontend/README.md#changes-since-the-ms1-mock-up)).

| Mockup | Screen |
|---|---|
| ![Mockup of the Sources screen: three loaded sources, a column mapping table, and a Run matching and reconciliation button](../containers/frontend/design/mockup-1-upload.png) | **Sources.** Loaded sources with their columns mapped to the target schema, a place to add another CSV, and one main button. |
| ![Mockup of the Review screen: the queue of uncertain values, the candidate values for Air Canada, and Accept, Edit and Unresolved buttons](../containers/frontend/design/mockup-2-review.png) | **Review.** A queue of values the model is unsure about. For the selected value: the candidates, the evidence, and Accept, Edit or Unresolved. |
| ![Mockup of the Export screen: consolidated records with a status per value and the provenance of the selected value](../containers/frontend/design/mockup-3-export.png) | **Export.** The consolidated records, the status of each value, its provenance, and the downloads. |

### The built screens

These are captures of the running app on the 39-company sample run, `p1_sample`, with the auto-accept threshold at
0.75. The screens match the mockups. The main button on Sources now reads **Review this run**, because the app did
not start a pipeline when it was built. The job flow below brings back the mockup's idea of a button that runs the
pipeline. Its own screens are shown under [flow 2](#primary-user-flows).

![The built Sources screen](screenshots/sources.png)

![The built Review screen](screenshots/review.png)

![The built Export screen](screenshots/export.png)

### Primary user flows

**Flow 1: review a run.** Built.

1. Open <http://localhost:3000>. The Sources page selects the newest run and lists its sources.
2. Press **Review this run**. The Review page lists the values below the auto-accept threshold, least confident first.
3. Pick a value. Compare its candidate values and the evidence. Type your name in **Reviewer**, then press
   **Accept**, **Edit** (type a correction) or **Mark unresolved**. The API saves each decision at once to an
   append-only log.
4. Optional: move the threshold slider to see how many values would be accepted at another confidence. The slider
   only changes the view. The URL keeps the threshold.
5. Open **Export**. Download the CSV with provenance, or the decision log.

**Flow 2: add a CSV source.** Built (MS4 phase B). With jobs off (the deployed app), Sources says so in one line and
shows no button.

| Step | Status |
|---|---|
| On Sources, choose a CSV under **Preview another source (CSV)**. The API shows each column, sample values and the attribute it suggests. Nothing is stored and nothing runs. | Built |
| Press **Run the pipeline with this file**. The New job page opens with the mapping filled in from the preview. | Built |
| Pick the ID column, check the mapping, pick the matching and fusion methods, press **Start the job**. The upload is limited to 25 MB, 20,000 rows and 50 columns. | Built |
| The job page follows the job: queued, preparing, matching ("k of N chunks matched"), merging, fusing, publishing, done. It survives a page refresh because the job ID is in the URL. | Built |
| On success, **Open the run** goes to the Review screen for the new run (flow 1). On failure, a plain message and **Retry** appear. | Built |

![The New job page with the mapping filled in from a CSV preview](screenshots/ms4-new-job.png)

![The job page while the chunks are matched](screenshots/ms4-job-running.png)

![A failed job with its message and Retry](screenshots/ms4-job-failed.png)

![The Review screen on the run the job made](screenshots/ms4-job-run-review.png)

**Flow 3: add one company.** Built (MS4 phase B). It is the same job flow, started from the **One company** tab:
type the company's fields (name, country, founded year and so on), press **Start the job**, follow the job, review the
new run. It produces a run from the three benchmark sources plus that one company.

Link corrections (splitting or moving matched records) are not part of MS4. Value corrections are: that is the
**Edit** button.

## 2. Solution Architecture

TrustMerge has two halves that share the `data/` folder: a batch pipeline, and the review app. In the diagrams,
boxes are Docker containers, cylinders are folders, the rounded box is Google's Gemini service, and the circle is the
reviewer. Arrows point the way data moves. The dotted arrow is a one-time call.

### The batch pipeline

Built. `scripts/pipeline.sh run` runs ingestion, matching and fusion in order, then starts the app.

```mermaid
---
config:
  look: classic
---
flowchart TB
    accTitle: TrustMerge pipeline
    accDescr: Ingestion reads the source tables and the target schema from the pinned MaDI-Bench copy and maps their columns with a schema mapping that Gemini on Vertex AI proposed once and that is saved in Git. It writes normalized tables. Matching reads them, groups each company's records, and writes clusters. Fusion reads the clusters, the normalized values, and the gold labels, picks one value per company and attribute with a confidence, and writes a run. The P1 importer writes a run from MaDI-Bench's stored P1 output in a separate clone. Evaluation grades a run against the gold labels and writes its results. The API reads the runs.

    madi[("<b>MaDI-Bench copy</b><br/><small>data/raw/madi</small>")]
    gemini(["<b>Gemini</b><br/><small>on Vertex AI</small>"])
    subgraph pipeline["scripts/pipeline.sh run"]
        ingest["<b>Ingestion</b><br/><small>maps columns, normalizes values</small>"]
        norm[("<b>Normalized tables</b><br/><small>data/normalized</small>")]
        match["<b>Matching</b><br/><small>groups each company's records</small>"]
        clusters[("<b>Clusters</b><br/><small>data/matching</small>")]
        fuse["<b>Fusion</b><br/><small>picks one value per company<br/>and attribute, with a confidence</small>"]
    end
    upstream[("<b>MaDI-Bench clone</b><br/><small>data/upstream/madi</small>")]
    p1["<b>P1 importer</b><br/><small>scripts/pipeline.sh import-p1</small>"]
    runs[("<b>Runs</b><br/><small>data/runs</small>")]
    api["<b>API</b><br/><small>see the review app</small>"]
    evalc["<b>Evaluation</b><br/><small>scripts/pipeline.sh eval</small>"]
    results[("<b>Evaluation results</b><br/><small>data/eval</small>")]

    madi -- "source tables,<br/>target schema" --> ingest
    gemini -. "schema mapping,<br/>one-time, saved in Git" .-> ingest
    ingest --> norm
    norm --> match
    match --> clusters
    clusters --> fuse
    norm -- "values" --> fuse
    madi -- "gold labels" --> fuse
    fuse --> runs
    upstream -- "stored P1 output" --> p1
    p1 --> runs
    runs --> api
    runs --> evalc
    madi -- "gold labels" --> evalc
    evalc --> results
```

### The review app

Built. `scripts/app.sh up` starts these two containers.

```mermaid
---
config:
  look: classic
---
flowchart LR
    accTitle: TrustMerge review app
    accDescr: The reviewer uses the React review app in a browser. nginx serves the app and forwards its API calls to the FastAPI API. The API reads the runs, scores each value's confidence, serves the review queue, and appends the reviewer's decisions to the decision logs, which it also reads back.

    reviewer(("Reviewer"))
    web["<b>Review app</b><br/><small>React, served by nginx</small>"]
    api["<b>API</b><br/><small>FastAPI: confidence,<br/>review queue, export</small>"]
    runs[("<b>Runs</b><br/><small>data/runs</small>")]
    reviews[("<b>Decisions</b><br/><small>data/reviews</small>")]

    reviewer <-- "browser" --> web
    web <-- "/api/ calls" --> api
    runs -- "read" --> api
    api <-- "append, read" --> reviews
```

### What each component does

| Component | Role | Status |
|---|---|---|
| `frontend` | React app. nginx serves it and forwards `/api/` calls to the API. The browser never holds the API key. | Built |
| `api` | FastAPI service. Reads runs, computes each value's confidence, serves the review queue, appends decisions, builds the exports. Never changes a run. | Built |
| `ingestion` | Maps each source's columns to the target schema and normalizes the values (PyDI). | Built |
| `matching` | Finds records of the same company (Splink) and groups them into clusters. | Built |
| `fusion` | Picks one value per company and attribute, with a confidence. Has a calibrated confidence model. | Built |
| `evaluation` | Grades runs and matching output with the benchmark's own scorer. | Built |
| `ml-workflow` | Two Kubeflow pipelines that run the containers above on Vertex AI. | Built (MS3) |
| `redis` | Keeps the job records and the two job queues. | Built |
| `worker` | Takes jobs from Redis and runs ingestion, matching and fusion as separate commands. | Built |

### What the job queue adds

Built (MS4 phase B). Before it, the app could only open runs that the pipeline had already written. The job queue lets
a user start a run from the browser.

Two new containers do the work. **Redis** is a small database that keeps data in memory and also writes it to disk.
**RQ** (Redis Queue) is a Python library: the API puts jobs in Redis, and separate **worker** processes take them
out and run them. Starting more worker containers runs more jobs at the same time.

The [data flow diagram](#4-data-flow-diagram) shows where Redis and the worker sit (dashed). The [sequence
diagram](#upload-a-csv-follow-the-job-review-the-run) shows the steps.

The design choices, in short:

- **Chunks.** A big upload is split into chunks of 2,000 rows (the default). Each chunk is matched as its own job, so
  several workers can share one upload. A final **reduce** step merges the chunks' matches, then runs fusion once.
- **Idempotency key.** The browser sends a random string with each start request. If the same request arrives
  twice (a double click, a network retry), the API returns the first job instead of starting a second one.
- **Atomic publish.** The worker writes the finished run to a staging folder, then renames it into
  `data/app_runs/` in one step. The API never sees a half-written run.
- **Jobs are off by default.** The API setting `TM_JOBS_ENABLED` defaults to false. Only the local Compose app turns
  it on. The deployed Cloud Run API keeps jobs off.
- **No gold labels in a user job.** Matching gets an empty labels folder and fusion runs with `--split none`.
  The benchmark's test set is never touched.
- **Jev runs only in the worker.** In the app, the key for it (`OPENROUTER_API_KEY`) is passed to the worker only;
  the fusion dev shell also reads it from `.env` for terminal trials. Live calls stay off until the team approves the
  key, data and budget.

On Google Cloud (MS3), the API and the review app run as two Cloud Run services, and two pipelines run the same
containers on Vertex AI. See the README's [Milestone 3 deliverables](../README.md#milestone-3-deliverables).

## 3. Technical Architecture

### Technologies

Versions are the ones pinned in the lock files and Dockerfiles.

| Layer | Technology | Used for |
|---|---|---|
| Frontend | React 18.3, TypeScript 5.9, Vite 8, react-router 7 | The three screens. `openapi-typescript` generates the API types from `containers/frontend/openapi.json`. |
| Web server | nginx 1.27 | Serves the built app. Forwards `/api/` to the API, adds the API key on the server, rate-limits calls, passes uploads through. |
| API | Python 3.12, FastAPI 0.143, uvicorn, pandas, python-multipart | Routes, confidence, review queue, decision log, CSV preview, exports. Pydantic models are the API contract. |
| Ingestion | PyDI (pinned commit), Gemini on Vertex AI | Schema mapping and normalization. Gemini proposed the mapping once. It is saved in Git, so a normal run never calls Gemini. |
| Matching | Splink 4.0 on DuckDB | One unsupervised model per pair of sources, saved and reused while its inputs are unchanged. |
| Fusion | Rules from the benchmark, scikit-learn 1.9 (logistic regression), Weights & Biases | Picks one value per company and attribute. The calibrated model turns agreement features into a confidence. |
| Evaluation | MaDI-Bench scorer (vendored, unchanged) | Grades fusion runs and matching output. |
| Data | Files under `data/`, DVC 3.67 on Google Cloud Storage, JSON Schemas in `docs/shared_formats/` | Hand-offs between containers and versioning of runs. |
| Packaging | Docker, Docker Compose 2.20 or newer, uv, Bash scripts in `scripts/` | One command runs the app. Each container has its own `pyproject.toml` and `uv.lock`. |
| Cloud (MS3) | Cloud Run, Cloud Logging, Secret Manager, Artifact Registry, Vertex AI training and Pipelines, Kubeflow Pipelines 2.18 | The public app and API, the training pipeline and the upload pipeline. |
| CI and tests | GitHub Actions, pytest and pytest-cov, Ruff, Vitest, ESLint, Playwright, httpx | Lint, tests, a 50% coverage floor and system tests on every pull request. See [testing](testing.md). |
| Job queue | Redis 7.4, RQ 2, a `tm-worker` process | Background jobs and chunked uploads. |
| Jev (in progress) | Jev model through OpenRouter's alpha endpoint | An extra matching method and an extra fusion method, run only in the worker. |

### Design patterns

Each pattern below was checked against the file named. All of them are in the code today.

| Pattern | How it is used here | Where | Status |
|---|---|---|---|
| Repository | `RunRepository` is the one place that finds run folders and loads them. It caches each parsed run until the run's files change. Routes ask it for a run and never read the folders themselves | `containers/api/src/trustmerge_api/runs.py` | Built |
| Append-only log | Each reviewer decision is a new line in `data/reviews/<run_id>.jsonl`. When the log is read, the latest line for a cell wins. Nothing is rewritten. Fusion's run folders are not changed after they are written | `reviews.py` (`ReviewLog.append`, `latest`) | Built |
| Typed API contract with generated TypeScript types | Pydantic models define the API and FastAPI writes the OpenAPI file. The frontend keeps a copy and generates its TypeScript types from it. A test fails when the copy is out of date | `models.py`, `containers/frontend/openapi.json`, `src/api/schema.d.ts`, `scripts/openapi.sh` | Built |
| Dependency injection | FastAPI's `Depends(get_services)` gives each route a `Services` object (settings, run repository, review log, metrics). Tests build the app with their own settings | `main.py`, `tests/conftest.py` | Built |
| Middleware chain | The request log, CORS and the API-key check wrap every request in a fixed order | `main.py`, `auth.py`, `observability.py` | Built |
| Pipeline of one-shot stages | Ingestion, matching and fusion each run to completion and exit. Matching's `block`, `score` and `cluster` stages record the hashes of their inputs, and a later stage refuses to run on changed inputs | `docker-compose.yml`, `containers/matching/cli.py` (`check_inputs`) | Built |
| Strategy | Fusion chooses its method by name (`naive`, `tuned` or `calibrated`). The methods write the same run format, so the app opens a run from any of them | `containers/fusion/src/fusion_engine/run_baseline.py` (`--method`) | Built |
| Cache | Matching saves each pair's trained model and reuses it while the sources, schema and settings are unchanged | `containers/matching/cli.py` (`--model-store`) | Built |
| Files, not code | Containers exchange files whose formats are JSON Schemas. No container imports another's code ([decision 8](decisions.md)) | `docs/shared_formats/` | Built |
| Secret kept at the edge | nginx adds the API key to forwarded calls, so the browser never holds it | `containers/frontend/nginx.conf.template` | Built |
| Producer and consumer (job queue) | The API is the producer: it validates a request, saves the input, and queues a job in Redis. Worker processes are the consumers: they take jobs through RQ and run them. More worker containers means more consumers | `containers/api/.../jobs/`, `containers/worker/` | Built |
| Map and reduce over chunks | The upload is split into chunks of 2,000 rows. Each `match_chunk` job matches one chunk (the map). The reduce step merges all chunks' links with the same one-to-one and one-record-per-source rules that matching already uses, then runs fusion once. The result does not depend on the order the chunks finish in | `containers/worker/`, matching's `merge` stage | Built |
| Idempotent request | The browser sends an `Idempotency-Key` with each start request. The same request twice gives back the first job | `containers/api/.../jobs/` | Built |
| Atomic publish | The worker writes a run to a staging folder and renames it into `data/app_runs/` in one step | `containers/worker/` | Built |
| Feature flag | `TM_JOBS_ENABLED` is off by default, so the deployed API has no job routes that work | `containers/api/.../config.py` | Built |

## 4. Data Flow Diagram

This is how data moves end to end: from the raw source tables, through preprocessing, matching and fusion, to the
API and the browser. Solid arrows are built. Dashed boxes and arrows are the in-progress job path.

```mermaid
---
config:
  look: classic
---
flowchart TB
    accTitle: TrustMerge data flow
    accDescr: Source tables from the MaDI-Bench copy go through ingestion, which writes normalized tables. Matching writes clusters and match probabilities. Fusion reads the clusters and the normalized values and writes a run folder with fused values, candidates and settings. The API reads the run, computes each value's confidence and serves it to the React app. The reviewer's decisions go back through the API into an append-only decision log, and the API builds the exports from the run and the log. The in-progress job path starts at an upload in the browser, which the API saves as a job folder. The API also writes the job record in Redis and queues a job. A worker takes it from Redis, runs ingestion, matching, merge and fusion on the job folder, and publishes a run into the app runs folder, which the API reads like any other run.

    subgraph prep["Preprocessing"]
        raw[("<b>Benchmark copy</b><br/><small>data/raw/madi: 3 source tables,<br/>target schema</small>")]
        ingest["<b>Ingestion</b><br/><small>map columns, normalize</small>"]
        norm[("<b>Normalized tables</b><br/><small>data/normalized</small>")]
    end
    subgraph model["Matching and fusion"]
        match["<b>Matching</b><br/><small>block, score, cluster</small>"]
        clusters[("<b>Clusters</b><br/><small>membership.csv, pairs.csv</small>")]
        fuse["<b>Fusion</b><br/><small>tuned rules, confidence model</small>"]
        runs[("<b>Run folder</b><br/><small>fused.csv, candidates.csv, run.json</small>")]
    end
    subgraph serve["API and frontend"]
        api["<b>API</b><br/><small>confidence, review queue, export</small>"]
        web["<b>Review app</b><br/><small>Sources, Review, Export</small>"]
        reviewer(("Reviewer"))
        log[("<b>Decision log</b><br/><small>data/reviews, append-only</small>")]
        export["<b>Export</b><br/><small>CSV with provenance,<br/>decision log</small>"]
    end
    subgraph jobpath["The job path"]
        redis[("<b>Redis</b><br/><small>job records, queues</small>")]
        jobs[("<b>Job folder</b><br/><small>data/jobs</small>")]
        worker["<b>Worker</b><br/><small>ingestion, chunk matching,<br/>merge, fusion</small>"]
        appruns[("<b>App runs</b><br/><small>data/app_runs</small>")]
    end

    raw --> ingest
    ingest --> norm
    norm --> match
    match --> clusters
    clusters --> fuse
    norm -- "values" --> fuse
    fuse --> runs
    runs -- "read" --> api
    api -- "JSON over HTTP" --> web
    web <--> reviewer
    web -- "decision" --> api
    api -- "append, read" --> log
    api --> export
    web -. "upload or one company" .-> api
    api -. "save input" .-> jobs
    api -. "job record, queue" .-> redis
    redis -. "next job" .-> worker
    jobs -.-> worker
    worker -. "publish by rename" .-> appruns
    appruns -. "read" .-> api
```

What each step passes on:

| From → to | What moves | Format |
|---|---|---|
| Benchmark copy → ingestion | The three source tables and the target schema | CSV, JSON |
| Ingestion → normalized tables | One cleaned table per source, plus `schema_mapping.csv`, `sources.json` and a manifest | CSV, JSON |
| Normalized tables → matching | The cleaned records | CSV |
| Matching → clusters | `membership.csv` (which cluster each record is in) and `pairs.csv` (match probabilities) | CSV |
| Clusters and normalized tables → fusion | The records, grouped by company | CSV |
| Fusion → a run folder | `fused.csv`, `candidates.csv`, `run.json`, optional `scores.json` | CSV, JSON |
| Run folder → API | The API reads the run and computes each value's confidence | files |
| API → browser | Runs, the review queue, records and the CSV preview | JSON over HTTP |
| Browser → API → decision log | A reviewer's decision | JSON, one line per decision in `data/reviews/<run_id>.jsonl` |
| API → browser | The consolidated CSV with provenance and the decision log | CSV, JSON Lines |
| Browser → API → job folder | An upload with its confirmed column mapping, or one company | multipart form, JSON |
| Job folder → worker → app runs | Ingestion, chunk matching, merge and fusion output, published as a new run | CSV, JSON |

### How a value's confidence reaches the screen

The confidence is computed in fusion. The API turns it into a status, and the review app only shows it. With the
calibrated method:

1. Fusion gives every candidate value the model's probability that it is correct, and writes it as the `score`
   column of `candidates.csv`. It writes the threshold frozen on validation as `threshold` in `run.json`, or `null`
   when no threshold keeps the 95% upper bound on the error of accepted values within the run's tolerance. The
   `jev` method writes Jev's probabilities in the same column and always writes `null`, because no Jev threshold is
   validated yet. The `naive` and `tuned` methods write no `score` column.
2. The API reads the run (`containers/api/src/trustmerge_api/runs.py`). A value's confidence is the highest `score`
   among the candidates that state the fused value. A run without a `score` column uses the smoothed share of
   sources that agree, (agreeing + 1) / (sources + 2), instead. The API says which one it used: `confidence_source`
   is `model` or `agreement`.
3. The run's default threshold is the `threshold` in `run.json`. A `null` becomes 1, so nothing is accepted
   automatically. A run whose `run.json` has no `threshold` uses the API's default, 0.75 (`TM_DEFAULT_THRESHOLD`).
4. The API gives every value a status (`auto_status` in `review.py`): unresolved when no source has a value,
   auto-accepted when the confidence is at or above the threshold, and needs review otherwise. The review queue
   lists the values that need review, least confident first.
5. The review app starts its threshold slider at the run's default (`default_threshold`). Moving the slider is a
   what-if: the app sends the new `threshold` to the API, which recounts the statuses and rebuilds the queue and
   the export. The run on disk never changes.

## 5. Sequence Diagram

Two flows. The first is the review of a run. The second is the job flow, and it ends with the same review steps.

### Review a run (built)

The reviewer opens a run, accepts one value and downloads the export. nginx sits between the browser and the API
and only forwards the calls.

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant W as Review app (browser)
    participant N as nginx
    participant A as API
    participant D as data folders

    R->>W: open the Sources page
    W->>N: GET /api/runs
    N->>A: forward the call
    A->>D: list the run folders
    D-->>A: run.json, fused.csv, candidates.csv
    A-->>W: the runs, each with its default threshold
    R->>W: press Review this run
    W->>A: GET /api/runs/RUN_ID/cells (needs_review, least confident first)
    A->>D: read the run and the decision log
    A-->>W: a page of cells with options, evidence and confidence
    R->>W: type a name and press Accept
    W->>A: POST /api/runs/RUN_ID/decisions
    A->>D: append one line to data/reviews/RUN_ID.jsonl
    A-->>W: 201 with the saved decision
    W->>A: GET the queue again
    A-->>W: one fewer value waiting, one more reviewed
    R->>W: open Export and press Download CSV
    W->>A: GET /api/runs/RUN_ID/export.csv
    A->>D: read the run and the decision log
    A-->>W: the CSV with provenance, decisions applied
```

### Upload a CSV, follow the job, review the run

The steps between the preview and the review are the job queue (MS4 phase B). `JOB_ID` stands for the job's
16-character ID, and `RUN_ID` for the new run's ID (`upload-<date>-<time>-<first 8 of JOB_ID>`).

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant W as Review app
    participant A as API
    participant Q as Redis
    participant K as Worker
    participant D as data folders

    R->>W: choose a CSV
    W->>A: POST /api/sources/preview
    A-->>W: columns and a suggested mapping
    R->>W: confirm the mapping and press Start the job
    W->>A: POST /api/jobs/batch with file, spec and Idempotency-Key
    A->>A: check size, rows, columns, mapping and key
    A->>D: save data/jobs/JOB_ID/input
    A->>Q: write the job record and queue prepare
    A-->>W: 201 JobStatus, state queued
    Note over W,A: the browser polls GET /api/jobs/JOB_ID every 2 s until the job ends
    Q->>K: prepare
    K->>D: run ingestion, split the upload into chunks
    K->>Q: queue one match_chunk job per chunk
    Q->>K: match_chunk, once per chunk
    K->>D: run matching on the chunk
    Note over Q,K: with several workers, chunks run side by side
    K->>Q: the last chunk is done, queue reduce
    Q->>K: reduce
    K->>D: merge the chunks' matches, run fusion once
    K->>D: rename the staging folder to data/app_runs/RUN_ID
    K->>Q: state succeeded, run_id set
    W->>A: GET /api/jobs/JOB_ID
    A-->>W: JobStatus with state succeeded and run_id
    R->>W: press Open the run
    W->>A: GET /api/runs/RUN_ID/cells
    A->>D: read data/app_runs/RUN_ID
    A-->>W: the new run's review queue
    R->>W: review values as in the first diagram
    W->>A: POST /api/runs/RUN_ID/decisions
    A->>D: append to data/reviews/RUN_ID.jsonl
```

## 6. API Contract Summary

The API is a FastAPI service. Locally it is at <http://localhost:9000>, with interactive documentation at
<http://localhost:9000/docs> and the OpenAPI file at <http://localhost:9000/openapi.json>. The frontend uses a copy,
[`containers/frontend/openapi.json`](../containers/frontend/openapi.json). Every endpoint is also described, with the
scoring rules, in the [API README](../containers/api/README.md#endpoints). Requests and responses are JSON, except the
CSV upload and the two downloads.

### Built endpoints

Endpoints that sort values into auto-accepted, needs review and unresolved take an optional `threshold` between 0
and 1. Without it, each run uses its own default.

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/api/health` | none | `{status, version, runs}` |
| GET | `/api/metrics` | none | Requests since start (counts, errors, p50 and p95 latency per route), responses per status, decisions per action |
| GET | `/api/schema` | none | The target attributes (`name`, `founded`, `country`, `city`, `industry`, `assets`, `revenue`, `keypeople`) |
| POST | `/api/sources/preview` | multipart `file` (a CSV, up to 25 MB) | `{filename, n_rows, n_columns, columns[], unmapped_required[]}`; each column has `name`, `non_empty`, `sample_values`, `suggested_attribute`, `score`. Nothing is stored |
| GET | `/api/runs` | none | A list of runs: `run_id`, `method`, `n_entities`, `n_cells`, `confidence_source`, `default_threshold`, `added_source`, `started_from` |
| GET | `/api/runs/{run_id}` | `threshold` | The run plus `sources`, `counts` per status, `per_attribute` counts and benchmark `scores` |
| GET | `/api/runs/{run_id}/cells` | `threshold`, `status` (default `needs_review`), `reviewed`, `attribute`, `q`, `sort`, `offset`, `limit` (default 50, at most 500) | A page `{total, offset, limit, items[]}` of cells, least confident first by default |
| GET | `/api/runs/{run_id}/cells/{cell_id}` | `threshold` | One cell with its options, evidence, `final_sources` and decision `history` |
| POST | `/api/runs/{run_id}/decisions` | `{cell_id, action: accept\|edit\|unresolved, value, reviewer, note}` | 201 with the saved decision |
| GET | `/api/runs/{run_id}/decisions` | none | The decision log |
| GET | `/api/runs/{run_id}/records` | `threshold`, `q`, `offset`, `limit` | A page of consolidated records, one per company, with the status of every value |
| GET | `/api/runs/{run_id}/export.csv` | `threshold` | The consolidated CSV with status, confidence and source records per value |
| GET | `/api/runs/{run_id}/decisions.jsonl` | none | The decision log as a download |

A **cell** is one fused value: one company and one attribute. Its main fields are `cell_id`, `entity_name`,
`attribute`, `fused_value`, `confidence`, `confidence_source` (`model` or `agreement`), `support` and `n_sources`,
`auto_status` and `final_status` (`auto_accepted`, `needs_review`, `unresolved`, or a reviewer's
`reviewer_accepted`, `reviewer_edited`, `reviewer_unresolved`), `evidence`, `options[]`, `candidates[]` and
`decision`.

Errors: 404 for an unknown run or cell, 422 for an invalid request (an edit with no value, an unreadable CSV), 413
for a preview over 25 MB, 507 when a run's decision log is full (when the deployment sets a limit), and 401 when the
deployed API's key is missing or wrong. Locally, no key is needed.

### Job endpoints

Built (MS4 phase B). The exact models are in `containers/api/src/trustmerge_api/jobs/models.py`. If they differ from
this summary, the code is right. The routes are always registered, so the OpenAPI file does not change with settings. With `TM_JOBS_ENABLED` off, every job route except `/api/capabilities` answers 503
`jobs_disabled`. They sit behind the same API-key check as the other routes.

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/api/jobs/batch` | multipart `file` (CSV) and `spec` (JSON: `source_name`, `mappings[]`, `matching_method`, `fusion_method`); header `Idempotency-Key` | 201 `JobStatus`, or 200 for a replay |
| POST | `/api/jobs/single` | JSON `{source_name, entry, matching_method, fusion_method}`; header `Idempotency-Key` | 201 or 200 `JobStatus` |
| GET | `/api/jobs` | `limit` (1 to 100, default 20), `offset`, `state` | `{items[], total}`, newest first |
| GET | `/api/jobs/{job_id}` | none | `JobStatus` |
| POST | `/api/jobs/{job_id}/retry` | header `Idempotency-Key` | A new job's `JobStatus`, with `retry_of` set |
| GET | `/api/capabilities` | none | `{jobs_enabled, queue_reachable, workers, jobs_available, max_upload_bytes, max_rows, max_columns, chunk_rows, jev_max_rows, matching, fusion}`: whether jobs are on and a worker is alive, the limits, and for each method whether it is available and why not. Never 503 |

`JobStatus` has `job_id`, `input_kind` (`batch` or `single`), `source_name`, `filename`, `n_rows`,
`matching_method` (`splink` or `jev`), `fusion_method` (`tuned`, `calibrated` or `jev`), `state` (`queued`,
`running`, `succeeded`, `failed`), `stage` (`queued`, `preparing`, `matching`, `merging`, `fusing`, `publishing`,
`done`), `chunks` (total, queued, running, succeeded, failed, skipped), the three timestamps, `run_id` (set only on
success), `retry_of` and `error` (a code and a plain message, set only on failure).

Every error body is `{"detail": {"code": "...", "message": "..."}}`. The main codes: `request_invalid` (422),
`jobs_disabled` and `queue_unavailable` (503), `idempotency_key_required` (400), `file_too_large`, `too_many_rows`
and `too_many_columns` (413), `idempotency_conflict`, `source_name_taken` and `job_not_failed` (409),
`job_not_found` (404), `method_unavailable` (503, a chosen method is not available, or a Jev job is over its row
cap), `method_combination_unsupported` (422, Jev matching with calibrated fusion), and a set of 422 codes for a bad
CSV or mapping (`csv_unreadable`, `csv_empty`, `spec_invalid`, `mapping_missing_id`, `id_empty`, `id_duplicate` and
others). The full table is in the [API README](../containers/api/README.md#jobs-ms4).

## 7. Code Organization

The repository separates the frontend, the backend and the data-science code into different folders. Each one is a
container with its own dependencies, tests and README.

```text
.
├── containers/
│   ├── frontend/      FRONTEND. React app and nginx: src/, e2e/ (Playwright), design/ (mockups), openapi.json
│   ├── api/           BACKEND. FastAPI service: src/trustmerge_api/, tests/, sample_data/ (the 39-company sample run)
│   ├── worker/        BACKEND. RQ worker that runs the three stage commands for a job
│   ├── ingestion/     DATA SCIENCE. Schema mapping and normalization
│   ├── matching/      DATA SCIENCE. Splink blocking, scoring and clustering
│   ├── fusion/        DATA SCIENCE. Fusion rules, confidence model, prediction service (fusion-serve)
│   ├── evaluation/    DATA SCIENCE. The grader (benchmark scorer)
│   └── ml-workflow/   DATA SCIENCE. Kubeflow pipelines that run the containers on Vertex AI
├── data/              Inputs and outputs, mounted at /data in every container: raw/, normalized/, matching/, runs/, reviews/
├── docs/              This document, the decision log, testing, shared_formats/ (the contracts between containers), evidence/
├── notebooks/         Fusion error analysis
├── scripts/           Scripts: app.sh, pipeline.sh, check.sh, openapi.sh, data.sh, deploy.sh, owner-setup.sh, test_summary.py
├── .github/workflows/ CI: tests.yml, dev-shells.yml, pr-reviewer.yml
└── docker-compose.yml One file that wires the containers together
```

The rules that keep the three areas apart:

- **The frontend talks only to the API.** It calls relative `/api/...` URLs, and its types are generated from the
  API's OpenAPI file. It has no access to `data/`.
- **The backend never runs data-science code in its own process.** The API reads the files that the
  data-science containers wrote. The worker runs ingestion, matching and fusion as separate commands
  and never imports them. The one exception on the data-science side is `fusion-serve`, a small prediction service
  that is tested but not deployed.
- **The data-science containers are command-line programs.** Each reads files and writes files, and none runs a web
  server except `fusion-serve`.
- **The contracts live in `docs/shared_formats/`** as JSON Schemas with examples. A change to a shared format
  updates the schema, the examples and the [team guide](team_guide.md) in the same pull request.
- **Every container is set up the same way:** a `Dockerfile`, a `docker-shell.sh` (a development shell with the repo
  mounted), dependency files (`pyproject.toml` with `uv.lock`, or `package.json` with `package-lock.json` for the
  frontend), its code and its tests.

Inside the API, the code map is in the [API README](../containers/api/README.md#code-map): `main.py` (routes),
`runs.py` (reads run folders and computes confidence), `agreement.py` (what counts as the same fact), `review.py`
(status and evidence), `reviews.py` (the decision log), `export.py` (the CSV with provenance), `schema.py`
(the target schema and the CSV preview's mapping suggester) and `models.py` (the OpenAPI contract). Inside the
frontend, `src/pages/` holds the three screens, `src/components/` the review card, provenance panel and upload box,
`src/utils/` the pure helpers, `src/api/` the client and generated types, and `src/data/` the source catalog.
