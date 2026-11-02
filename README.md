# TrustMerge: Knowing When to Trust the Merge

AC215 Fall 2026 project by Niloofar Karimi, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree. TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence. Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values and their sources. The goal is to raise the share of values accepted automatically while keeping the error rate of accepted values below a chosen tolerance.

Ingestion (which also normalizes the source tables), matching, fusion, evaluation, the API, and the review app are implemented. `just run` runs ingestion, matching, fusion, the API, and the app end to end; `just fusion-run` measures fusion alone with the benchmark's gold clusters ([Run the whole pipeline](#run-the-whole-pipeline)). Evaluation grades runs and matching output with the benchmark's own scorer (`just eval-run`). The API scores each value's confidence from source agreement, with the same formula as fusion; see the [API README](containers/api/README.md) for the scoring rules.

## Milestone 3 deliverables

The [Milestone 3 page](https://harvard-iacs.github.io/2026-AC215/milestone3/) asks for the model integrated into a running system: training, deployment, an API, and monitoring. It is due on 12 November as the `milestone3` branch. Each requirement, its status on 2 November, and where to find it:

| Requirement | Status | Where |
|---|---|---|
| Experiment tracking with W&B or an equivalent | Not started | |
| A serverless training run on Vertex AI, logged and reproducible | Not started. Matching trains its Splink models and fusion tunes its rules on the local machine only | [Run the whole pipeline](#run-the-whole-pipeline) |
| Multi-GPU or distributed training, if applicable | Not planned: Splink runs on DuckDB on the CPU, and the planned confidence model is a logistic regression on about 2,000 candidate rows ([plan](docs/plan.md#7-roadmap-after-ms2)) | |
| An automated ML pipeline on Vertex AI Pipelines or an equivalent, covering preprocessing, training, or evaluation | Not started. `just run` chains ingestion, matching, and fusion with Docker Compose on the local machine | [Run the whole pipeline](#run-the-whole-pipeline) |
| The model or API deployed on Cloud Run or Cloud Functions, reachable by the teaching staff, with how to redeploy | Not started. The API and the app run locally with `just app`; the API image already listens on `$PORT`, as Cloud Run expects | [Run the application](#run-the-application) |
| Monitoring: at least logging with Cloud Logging, what is monitored, and how to see the logs | Not started on Google Cloud. Locally, the API logs every request, and any run folder it cannot read, to standard output (`just app-logs`) | |
| A working API that exposes the model's predictions | Done: every fused value with its confidence, its status (auto-accepted, needs review, or unresolved), and its candidate values with their sources | [Call the API](#call-the-api) |
| API documentation: endpoints, input and output format, example requests | Done | [Call the API](#call-the-api) and the [endpoint table](containers/api/README.md#endpoints) |
| API tests | Done: the API test suite (`just api-test`), which CI runs on every pull request and on `main` | [containers/api/tests](containers/api/tests) |
| README: changes since MS2; how to reproduce training, deploy the service, run the ML pipeline, and call the API | Changes and calling the API are written; training, deployment, and the pipeline follow once they exist | [Changes since Milestone 2](#changes-since-milestone-2) |
| Screenshots under `docs/`: a training run tracked in W&B, and the deployed service answering a request (for example a `curl` call) | Not started | |

### Changes since Milestone 2

The `milestone2` branch is at `46cb7fd`. Since then:

- Every part can be developed inside its own container with only Docker, Git, and Bash on the computer: `containers/<part>/docker-shell.sh` opens a shell with the code mounted, and an editor can attach to it ([Develop inside a container](#develop-inside-a-container)).
- [Call the API](#call-the-api) documents the endpoints with example requests and responses.

## Milestone 2 deliverables

TrustMerge works on tables, not text or images, so the course's track for vision and other modalities applies: an ingestion and preprocessing pipeline and a baseline model, with no RAG pipeline. Each deliverable on the [Milestone 2 page](https://harvard-iacs.github.io/2026-AC215/milestone2/) and where to find it:

| Deliverable | Where |
|---|---|
| Screenshot of running instances | [running-containers.png](docs/screenshots/running-containers.png): terminal screenshot of a successful `just run pipeline` with the earlier launcher on 10/20, showing ingestion, matching, and fusion exiting 0, the healthy API, and the running web server. The earlier run's [Compose status](docs/evidence/ms2-docker/logs/compose-ps.txt) records the same successful stage states |
| Dockerfiles and build instructions | A `Dockerfile` in each of the six `containers/<name>/`. `just run` builds the five pipeline and app images; `just eval-run` builds evaluation. Without just: `docker compose --profile pipeline --profile matching --profile eval build` |
| `pyproject.toml` with uv for each container | `containers/ingestion`, `containers/matching`, `containers/fusion`, `containers/evaluation`, and `containers/api`, each with a `uv.lock`. The frontend is TypeScript (`package.json` and `package-lock.json`, installed with `npm ci`) |
| `docker-compose.yml` and scripts | [docker-compose.yml](docker-compose.yml), with the batch stages in the `pipeline` profile (matching in `matching`, evaluation in `eval`), and the [justfile](justfile) |
| Pipeline that runs with one command | `just run`: ingestion, matching, fusion, then the API and the review app. Select the new run in the app |
| Pipeline documentation and exact run instructions | [Architecture](#architecture), [Data flow](#data-flow), and [Run the whole pipeline](#run-the-whole-pipeline) |
| Evidence that it works end to end | [Verified Docker run and evaluation](#verified-docker-run-and-evaluation): ingestion, matching, fusion, the API, and the app, with stage logs and matching/fusion evaluation results. [docs/evidence/ms2-run](docs/evidence/ms2-run/README.md) preserves the earlier gold-cluster runs and failure check; [trace-qualcomm.md](docs/evidence/ms2-run/trace-qualcomm.md) follows one company from its raw source rows to the API |
| Data versioning | Git for the inputs and normalized tables, DVC for the runs ([Data versioning](#data-versioning)). Ingestion and fusion each write a `manifest.json` with the code version, the MaDI-Bench commit, and the sha256 of the normalized tables |
| Ingestion and preprocessing pipeline | [containers/ingestion](containers/ingestion/README.md): schema matching with Gemini (cached in Git) and PyDI normalization |
| Baseline model, with datasets, hyperparameters, and versions | [containers/matching](containers/matching/README.md): an unsupervised Splink matcher, one model per pair of sources, with its blocking, comparison levels, and cutoff documented and each trained model saved in `data/matching/models/`. [containers/fusion](containers/fusion/README.md): rule-based fusion that picks one rule per attribute on the validation split. The chosen rules are in [tuned_rules.json](docs/evidence/ms2-run/results/tuned_rules.json); the parameters (tolerance, bootstrap samples, seed) and the code and data versions are in each run's [manifest.json](docs/evidence/ms2-run/results/manifest.json) |
| Experiment logs, early results, and the next iteration | [Early results and next steps](#early-results-and-next-steps), the [results of the evidence run](docs/evidence/ms2-run/README.md#results), and the [fusion error analysis notebook](notebooks/fusion_error_analysis.ipynb) |
| App mock-up and a working skeleton with UI and backend | Mock-up: its three boards as images ([upload](containers/frontend/design/mockup-1-upload.png), [review](containers/frontend/design/mockup-2-review.png), [export](containers/frontend/design/mockup-3-export.png)), the interactive [design/TrustMerge.html](containers/frontend/design/TrustMerge.html) (download and open it in a browser), and the [changes since MS1](containers/frontend/README.md#changes-since-the-ms1-mock-up). App: the React review app calling the FastAPI API ([Application screenshots](#application-screenshots)) |

## Repository layout

| Path | Content |
|---|---|
| `justfile` | Project commands for running the pipeline and the app, tests, API generation, and P1 imports (`just --list`) |
| `containers/ingestion` | Schema matching, PyDI normalization, and one cleaned CSV per source; ingestion and normalization share this one container ([README](containers/ingestion/README.md)) |
| `containers/fusion` | Fusion baselines, per-value confidence, accept/review decisions, thresholds, and error analysis ([README](containers/fusion/README.md)) |
| `containers/evaluation` | The grader: scores fusion runs and matching output against the MaDI-Bench gold with the benchmark's own scorer ([README](containers/evaluation/README.md)) |
| `containers/matching` | Entity matching: a Splink model per pair of sources, then clusters of records of the same company ([README](containers/matching/README.md)) |
| `containers/api` | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | React review app ([README](containers/frontend/README.md)) |
| `data/raw/madi/` | Committed MaDI-Bench inputs at the team-pinned revision ([provenance](data/raw/madi/SOURCE.md)) |
| `data/normalized/` | Committed source CSVs and the cached schema mapping |
| `data/matching/` | Matching output: `membership.csv`, `pairs.csv`, `metrics.json`, the trained models, and a manifest; ignored by Git and not yet versioned with DVC |
| `data/eval/` | Evaluation results, one JSON file per graded run or membership; ignored by Git |
| `data/runs/<run_id>/` | Runs read by the API: fusion runs from `just run` and imported runs such as `p1_stored`; versioned with DVC through `data/runs.dvc` ([Data versioning](#data-versioning)) |
| `data/reviews/<run_id>.jsonl` | Append-only reviewer decision logs, in the team's review format; ignored by Git |
| `data/logs/<run_id>/` | Historical stage logs and timings from the earlier launcher; ignored by Git. Current `just run` streams stage logs to the terminal |
| `docs/` | [Project plan](docs/plan.md), [decision log](docs/decisions.md), [team guide](docs/team_guide.md) ([PDF](docs/TrustMerge_Team_Guide.pdf)), [shared file formats](docs/shared_formats/), [evidence of the MS2 pipeline run](docs/evidence/ms2-run/README.md), and [Claude PR reviewer](docs/pr-reviewer.md) |
| `notebooks/` | [Fusion error analysis](notebooks/fusion_error_analysis.ipynb) |
| `AGENTS.md` | Repository instructions for coding agents, including the required PR review loop |
| `CLAUDE.md`, `GEMINI.md` | Import the shared instructions from `AGENTS.md` for Claude Code and Gemini CLI |

## Architecture

The architecture is drawn in the [C4 model](https://c4model.com/): a system context diagram (level 1) and a container diagram (level 2). In the course's terms, these are the solution and technical architecture views.

### System context

```mermaid
---
title: System context diagram for TrustMerge
config:
  flowchart:
    wrappingWidth: 200
    diagramPadding: 8
---
flowchart TB
    accTitle: System context diagram for TrustMerge (C4 level 1)
    accDescr: A reviewer uses TrustMerge in a web browser to review uncertain values and export consolidated records. A pipeline operator runs the pipeline (ingestion, matching, then fusion) and the P1 importer with Docker and just. TrustMerge requests a schema mapping from Gemini on Vertex AI when no cached mapping exists, and imports stored P1 outputs from a local clone of the MaDI-Bench repository.

    reviewer@{ shape: person, label: "<b>Reviewer</b><br/><small>[Person]</small><br/><small>Checks uncertain values and exports consolidated records.</small>" }
    operator@{ shape: person, label: "<b>Pipeline operator</b><br/><small>[Person]</small><br/><small>Team member who runs the batch jobs by hand.</small>" }
    tm["<b>TrustMerge</b><br/><small>[Software System]</small><br/><small>Gives fused company values a confidence and sends uncertain ones to a reviewer.</small>"]
    gemini["<b>Gemini on Vertex AI</b><br/><small>[Software System, external]</small><br/><small>Google LLM that proposes schema mappings.</small>"]
    madi["<b>MaDI-Bench repository</b><br/><small>[Software System, external]</small><br/><small>Public benchmark: inputs, gold labels, stored P1 outputs.</small>"]

    reviewer -- "Reviews uncertain values and exports consolidated records<br/><small>[web browser, HTTP]</small>" --> tm
    operator -- "Runs the pipeline and the P1 importer<br/><small>[Docker, just]</small>" --> tm
    tm -- "Requests a schema mapping when no cached mapping exists<br/><small>[HTTPS, Vertex AI]</small>" --> gemini
    tm -- "Imports stored P1 outputs from a local clone of<br/><small>[Git clone, read-only mount]</small>" --> madi

    classDef person fill:#08427B,stroke:#5A8FCC,color:#fff
    classDef system fill:#1168BD,stroke:#0B4884,color:#fff
    classDef external fill:#6B6B6B,stroke:#B0B0B0,stroke-width:2px,color:#fff
    class reviewer,operator person
    class tm system
    class gemini,madi external
```

Dark-blue figures are people, the blue box is TrustMerge, and grey boxes are external systems. Each arrow points from the element that starts the interaction; its label gives the intent, then the technology in brackets. P1 is MaDI-Bench's human-designed PyDI pipeline, whose stored output TrustMerge imports. MaDI-Bench's inputs and gold labels are not fetched at run time: an unchanged copy pinned to one upstream revision is committed in `data/raw/madi/` ([provenance](data/raw/madi/SOURCE.md)) and appears below as the Benchmark inputs store.

### Containers

```mermaid
---
title: Container diagram for TrustMerge
config:
  flowchart:
    wrappingWidth: 200
    diagramPadding: 8
---
flowchart TB
    accTitle: Container diagram for TrustMerge (C4 level 2)
    accDescr: A reviewer, outside the dashed TrustMerge boundary, uses the React review app in the browser. The nginx web server delivers the app to the browser and proxies its /api/ calls to the FastAPI API, which scores confidence, reads run folders, appends to and reads decision logs, exports records and previews uploaded CSV files. A pipeline operator runs the Ingestion CLI. Ingestion reads source tables, the target schema, taxonomies and the mapping gold from Benchmark inputs (the pinned MaDI-Bench copy), reads the cached schema mapping from and writes normalized CSV tables, source dates and a manifest to Normalized data, and asks Gemini on Vertex AI for a mapping when no cache exists. Matching reads the normalized tables and passes clusters to Fusion. Fusion reads source values and source dates from Normalized data and writes runs with fused values, candidates, decisions and benchmark scores to the run folders. Evaluation reads fusion gold labels from Benchmark inputs and fused values and membership from the run folders. Relationships described in the text, not drawn: the operator starts matching and fusion after ingestion with just run, and evaluation with just eval-run; matching reads the target schema from Benchmark inputs; fusion reads the gold clusters, gold labels, GICS taxonomy and raw source tables from Benchmark inputs, using the gold clusters in place of Matching's with just fusion-run; and evaluation writes its results to data/eval. The operator also runs the P1 importer, which reads stored P1 output from a sparse clone of the MaDI-Bench repository and writes a run folder.

    %% Statement order is tuned for the ELK layout; reordering lines changes the drawing.
    %% Labels are hand-wrapped to keep the drawing at most about 1058px wide (scale 0.85 or more
    %% in GitHub's 900px README column); recheck the width and label overlaps after any wording change.
    operator@{ shape: person, label: "<b>Pipeline operator</b><br/><small>[Person]</small><br/><small>Team member who<br/>runs the batch<br/>jobs by hand.</small>" }
    reviewer@{ shape: person, label: "<b>Reviewer</b><br/><small>[Person]</small><br/><small>Checks uncertain<br/>values and exports<br/>consolidated records.</small>" }
    subgraph tm["<b>TrustMerge</b><br/><small>[Software System]</small>"]
        match["<b>Matching</b><br/><small>[Container: Python CLI,<br/>Splink, PyDI]</small><br/><small>Batch job: clusters<br/>records of the<br/>same company.</small>"]
        raw@{ shape: cyl, label: "<b>Benchmark inputs</b><br/><small>[Container: CSV, JSON,<br/>XML files in<br/>data/raw/madi]</small><br/><small>Pinned MaDI-Bench copy:<br/>source tables, schema,<br/>taxonomies, gold labels.</small>" }
        evalc["<b>Evaluation</b><br/><small>[Container: Python CLI,<br/>tm-eval]</small><br/><small>Scores fused values<br/>and clusters against<br/>gold labels.</small>"]
        ingest["<b>Ingestion</b><br/><small>[Container: Python CLI,<br/>PyDI]</small><br/><small>Batch job: maps source<br/>columns to the target<br/>schema, normalizes values.</small>"]
        fuse["<b>Fusion</b><br/><small>[Container: Python CLI,<br/>pandas]</small><br/><small>Batch job: fuses each<br/>cluster, scores confidence,<br/>decides accept or review;<br/>can use gold clusters<br/>in place of Matching's.</small>"]
        norm@{ shape: cyl, label: "<b>Normalized data</b><br/><small>[Container: CSV, JSON<br/>files in<br/>data/normalized]</small><br/><small>One table per source,<br/>the mapping cache,<br/>source dates and<br/>a manifest.</small>" }
        app["<b>Review app</b><br/><small>[Container: TypeScript,<br/>React SPA in the<br/>browser]</small><br/><small>Lets the reviewer<br/>decide values and<br/>download exports.</small>"]
        web["<b>Web server</b><br/><small>[Container: nginx]</small><br/><small>Serves the built app<br/>and proxies /api/ to<br/>the API.</small>"]
        api["<b>API</b><br/><small>[Container: Python,<br/>FastAPI]</small><br/><small>Scores confidence,<br/>serves the review queue,<br/>records decisions,<br/>exports records,<br/>previews uploaded CSVs;<br/>ships the p1_sample run.</small>"]
        logs@{ shape: cyl, label: "<b>Decision logs</b><br/><small>[Container:<br/>JSONL files in<br/>data/reviews]</small><br/><small>Append-only<br/>reviewer decisions<br/>per run.</small>" }
        runs@{ shape: cyl, label: "<b>Run folders</b><br/><small>[Container: CSV + JSON<br/>files in data/runs]</small><br/><small>Fused values, candidates<br/>and benchmark scores.</small>" }
        importer["<b>P1 importer</b><br/><small>[Container: Python CLI,<br/>tm-import-pydi]</small><br/><small>One-off job on the API<br/>image; turns stored P1<br/>output into a run.</small>"]
    end
    gemini["<b>Gemini on<br/>Vertex AI</b><br/><small>[Software System,<br/>external]</small><br/><small>Google LLM that<br/>proposes schema<br/>mappings.</small>"]
    madi["<b>MaDI-Bench<br/>repository</b><br/><small>[Software System,<br/>external]</small><br/><small>Public benchmark:<br/>inputs, gold labels,<br/>stored P1 outputs.</small>"]

    %% Invisible links only rank nodes (Evaluation just above Run folders, Fusion below
    %% Normalized data, P1 importer below Run folders); the real arrows keep their direction.
    evalc ~~~ runs
    norm ~~~ fuse
    runs ~~~ importer

    reviewer -- "Reviews values and<br/>exports records using<br/><small>[web browser]</small>" --> app
    app -- "Sends /api/*<br/>calls to<br/><small>[HTTP: JSON,<br/>CSV, JSONL]</small>" --> web
    web -- "Delivers to<br/>the browser<br/><small>[HTTP,<br/>localhost:3000]</small>" --> app
    web -- "Proxies /api/*<br/>requests to<br/><small>[HTTP, api:9000]</small>" --> api
    api -- "Appends to<br/>and reads<br/><small>[JSONL<br/>append/read]</small>" --> logs
    api -- "Reads runs<br/>from<br/><small>[file read]</small>" --> runs
    evalc p6@-->|"Reads fusion<br/>gold labels from<br/><small>[read-only mount]</small>"| raw
    evalc p5@-->|"Reads fused<br/>values and<br/>membership from<br/><small>[CSV files]</small>"| runs
    fuse p3@-->|"Reads source<br/>values and dates<br/>from<br/><small>[CSV, JSON]</small>"| norm
    match p1@-->|"Reads<br/>tables from<br/><small>[CSV]</small>"| norm
    fuse p4@-->|"Writes<br/>runs to<br/><small>[CSV, JSON,<br/>JSONL files]</small>"| runs
    match p2@-->|"Passes<br/>clusters to<br/><small>[CSV file in<br/>data/matching]</small>"| fuse
    operator -- "Runs<br/><small>[just run,<br/>just ingest]</small>" --> ingest
    ingest -- "Requests a schema<br/>mapping when no<br/>cache exists<br/><small>[HTTPS, Vertex AI]</small>" --> gemini
    ingest -- "Reads source tables,<br/>schema, taxonomies,<br/>mapping gold from<br/><small>[read-only mount]</small>" --> raw
    ingest -- "Reads the cached<br/>mapping from and<br/>writes tables, dates,<br/>a manifest to<br/><small>[CSV, JSON]</small>" --> norm
    operator -- "Runs<br/><small>[just import-p1]</small>" --> importer
    importer -- "Writes the<br/>p1_stored run to<br/><small>[CSV/JSON files]</small>" --> runs
    importer -- "Reads stored P1<br/>output from a<br/>sparse clone of<br/><small>[Git clone, read-only mount]</small>" --> madi

    classDef person fill:#08427B,stroke:#5A8FCC,color:#fff
    classDef container fill:#2F74B5,stroke:#1F5A93,color:#fff
    classDef external fill:#6B6B6B,stroke:#B0B0B0,stroke-width:2px,color:#fff
    classDef boundary fill:none,stroke:#6E7781,stroke-dasharray:8 4
    class reviewer,operator person
    class app,web,api,importer,ingest,match,fuse,evalc,raw,norm,runs,logs container
    class gemini,madi external
    class tm boundary
```

- Blue boxes are containers (applications or jobs), and blue cylinders are data stores (folders under `data/` on the host). Grey boxes with an "external" type line are external systems; grey boxes on lines are relationship labels.
- The dashed grey frame is the TrustMerge boundary.
- Read each arrow as a sentence that starts at its source, for example "API appends to and reads Decision logs". Arrows show which element uses which, not the direction data moves.
- The web server is the Compose service `frontend`. The API is the service `api`, reached at `api:9000` on the Compose network.
- Some relationships are left out to keep the drawing within the README column. The operator starts Matching and Fusion too (`just run` runs ingestion, matching, then fusion) and Evaluation (`just eval-run`). Matching reads the target schema from Benchmark inputs. Fusion reads the gold clusters, the gold labels, the GICS taxonomy, and the raw source tables (only to classify errors) from Benchmark inputs; `just fusion-run` uses the gold clusters in place of Matching's. Evaluation writes one JSON result per graded run or membership to `data/eval/`.

`just app` starts only the web server and the API with Docker Compose. Both are published on 127.0.0.1, at ports 3000 and 9000, because the API has no authentication. The web server starts once the API passes its health check. The [Compose configuration](docker-compose.yml) mounts the repository's `data/` at `/data` in the API container. The API treats run files as read-only and saves decisions separately; this is application behavior, not a read-only Docker mount. The bundled 39-company sample run, [p1_sample](containers/api/sample_data/runs/p1_sample/), is part of the API image. The API's interactive docs are at http://localhost:9000/docs.

Ingestion, matching, fusion, evaluation, and the P1 importer are batch jobs that a team member starts by hand. `just run` runs ingestion, matching, and then fusion as sequential one-off Compose services, then starts the API and the web server ([Run the whole pipeline](#run-the-whole-pipeline)). Ingestion also runs alone through `just ingest`, or interactively through `containers/ingestion/docker-shell.sh` ([Run ingestion](#run-ingestion)), matching alone through `just match`, and fusion alone through `just fusion-run`. The importer runs through `just import-p1`, which starts `tm-import-pydi` in a one-off container of the API image ([Import the stored P1 fusion run](#import-the-stored-p1-fusion-run)). For frontend development, `just frontend-dev` serves the app with Vite on :5173 and proxies `/api` to the API on :9000.

Evaluation runs on demand with `just eval-run` (Compose profile `eval`). With `just fusion-run` (`--clusters gold` by default), fusion reads the benchmark's gold clusters instead of matching's output: an oracle that measures fusion alone. There is no separate preprocessing container: its planned role in [docs/plan.md](docs/plan.md), PyDI normalization, is done by ingestion in the same container.

## Data flow

The data flow is a leveled data-flow diagram (DFD) in Yourdon–DeMarco notation. The context diagram shows TrustMerge as a single process and the data it exchanges with external entities. The level-1 diagram splits that process into numbered processes and data stores, and the flows crossing its edge match the context diagram.

Circles are processes; their numbers are references, not an order. Pairs of parallel lines are data stores, rectangles are external entities, and each arrow is labelled with the data it carries.

### Context diagram

```mermaid
---
title: Context diagram (DFD level 0)
config:
  layout: dagre
  look: classic
  flowchart:
    wrappingWidth: 200
    curve: monotoneY
    minNodeWidth: 160
    rankSpacing: 45
---
flowchart TB
    accTitle: TrustMerge context diagram (DFD level 0)
    accDescr: The whole TrustMerge system is process 0. MaDI-Bench supplies benchmark inputs, stored P1 fusion output, and gold clusters and fusion gold labels. TrustMerge sends sample rows and the target schema to Gemini on Vertex AI and receives a schema mapping. The reviewer sends a run choice, threshold and decisions, an export request and a CSV file to preview, and receives the run list, benchmark scores, review queue and evidence, the consolidated records and decision log, and a column profile with a suggested mapping.

    %% Every flow here reappears with the same name at the boundary of the level-1 diagram.
    %% Layout notes (dagre): Gemini is declared first so it sits above process 0;
    %% minNodeWidth 160 widens the Reviewer box so its six arrows stay apart.
    %% The three flows into the Reviewer answer, left to right, the three flows out of it.
    %% Rendering notes: look: classic avoids the neo look's fading dark-mode outlines;
    %% linkStyle default draws every flow at 1.5px. Label line breaks are set by hand to keep
    %% lines clear of other labels and the diagram about 900px wide; re-render after any change.

    gemini["Gemini on Vertex AI"]
    madi["MaDI-Bench"]
    p0@{ shape: circle, label: "0<br/>TrustMerge" }
    reviewer["Reviewer"]

    madi -->|"Benchmark<br/>inputs"| p0
    madi -->|"Stored P1<br/>fusion output"| p0
    madi -->|"Gold clusters,<br/>fusion gold labels"| p0
    gemini -->|"Schema<br/>mapping"| p0
    p0 -->|"Sample rows,<br/>target schema"| gemini
    reviewer -->|"Run choice,<br/>threshold, decisions"| p0
    p0 -->|"Run list,<br/>benchmark scores,<br/>review queue,<br/>evidence"| reviewer
    reviewer -->|"Export<br/>request"| p0
    p0 -->|"Consolidated<br/>records, decision log"| reviewer
    reviewer -->|"CSV file<br/>to preview"| p0
    p0 -->|"Column<br/>profile,<br/>suggested<br/>mapping"| reviewer

    linkStyle default stroke-width:1.5px
```

### Level 1

```mermaid
---
title: Level-1 data-flow diagram
config:
  layout: dagre
  look: classic
  flowchart:
    wrappingWidth: 200
    curve: monotoneY
    minNodeWidth: 0
    nodeSpacing: 20
    rankSpacing: 45
---
flowchart TB
    accTitle: TrustMerge level-1 data-flow diagram (processes 1 to 8)
    accDescr: Process 1 Normalize sources reads benchmark inputs from MaDI-Bench, sends sample rows and the target schema to Gemini on Vertex AI and receives a schema mapping, and writes normalized records and source dates to store D1 Normalized source tables. Process 2 Match entities reads normalized records from D1 and passes cluster membership and match scores to process 3 Fuse values. Process 3 can instead read gold clusters from MaDI-Bench, drawn a second time as MaDI-Bench*, and it reads fusion gold labels and benchmark inputs (the GICS taxonomy and the raw source tables) from there; it reads source values and source dates from D1 and writes fused values, candidates, membership and scores to store D2 Fusion runs. Process 4 Import stored P1 run reads stored P1 fusion output from MaDI-Bench* and writes run files to D2. Process 5 Evaluate reads fused values and membership from D2 and fusion gold labels from MaDI-Bench* and writes benchmark scores to store D4 Evaluation results. Process 6 Review values reads run files from D2 and the decision history from store D3 Review decisions, receives the reviewer's run choice, threshold and decisions, returns the run list, benchmark scores, review queue and evidence, and writes decision records to D3. Process 7 Export records reads run files from D2 and the decision history from D3, receives an export request and returns the consolidated records and decision log. Process 8 Preview uploaded CSV receives a CSV file to preview and returns a column profile and suggested mapping.

    %% Layout notes (dagre): declaration order is significant.
    %% - Process 5 is declared first, so the D2 -> 5 flow is the reversed one and 5 sits above D2.
    %% - "6 -> Reviewer" precedes "6 -> D3" and "D2 -> 6" precedes "D2 -> 7", so the Reviewer
    %%   and D3 sit side by side between processes 6 and 7.
    %% - MaDI-Bench* is the same external entity as MaDI-Bench, drawn twice to avoid long lines.
    %% - "gemini ~~~ madi2" is an invisible link that only aligns Gemini above MaDI-Bench*.
    %% Rendering notes:
    %% - look: classic replaces GitHub's default neo look, whose dark-mode gradient outline fades
    %%   the right half of every store line and bubble below 3:1 contrast.
    %% - linkStyle default draws every flow at 1.5px.
    %% - Label line breaks are set by hand to keep lines clear of other labels and the diagram
    %%   about 900px wide. Re-render after any label change.

    p5@{ shape: circle, label: "5<br/>Evaluate" }
    d4@{ shape: datastore, label: "D4 Evaluation results<br/><small>data/eval/&lt;name&gt;_&lt;split&gt;.json</small>" }
    madi["MaDI-Bench"]
    gemini["Gemini on Vertex AI"]
    p1@{ shape: circle, label: "1<br/>Normalize<br/>sources" }
    d1@{ shape: datastore, label: "D1 Normalized<br/>source tables<br/><small>data/normalized/&lt;source&gt;.csv,<br/>sources.json, manifest.json</small>" }
    p2@{ shape: circle, label: "2<br/>Match<br/>entities" }
    madi2["MaDI-Bench*<br/><small>(drawn twice)</small>"]
    p3@{ shape: circle, label: "3<br/>Fuse<br/>values" }
    p4@{ shape: circle, label: "4<br/>Import<br/>stored P1<br/>run" }
    d2@{ shape: datastore, label: "D2 Fusion runs<br/><small>data/runs/&lt;run_id&gt;/<br/>+ bundled p1_sample</small>" }
    p6@{ shape: circle, label: "6<br/>Review<br/>values" }
    reviewer["Reviewer"]
    d3@{ shape: datastore, label: "D3 Review decisions<br/><small>data/reviews/<br/>&lt;run_id&gt;.jsonl</small>" }
    p7@{ shape: circle, label: "7<br/>Export<br/>records" }
    p8@{ shape: circle, label: "8<br/>Preview<br/>uploaded<br/>CSV" }

    madi -->|"Benchmark<br/>inputs"| p1
    p1 -->|"Normalized<br/>records,<br/>source dates"| d1
    p1 -->|"Sample rows,<br/>target schema"| gemini
    gemini -->|"Schema<br/>mapping"| p1
    d1 f1@-->|"Normalized<br/>records"| p2
    p2 f2@-->|"Cluster membership,<br/>match scores"| p3
    d1 f3@-->|"Source<br/>values,<br/>source<br/>dates"| p3
    p3 f4@-->|"Fused values,<br/>candidates,<br/>membership,<br/>scores"| d2
    madi2 f5@-->|"Fusion gold<br/>labels"| p5
    madi2 -->|"Gold<br/>clusters,<br/>fusion gold<br/>labels,<br/>benchmark<br/>inputs"| p3
    madi2 -->|"Stored P1<br/>fusion output"| p4
    p4 -->|"Run files"| d2
    d2 f6@-->|"Fused values,<br/>membership"| p5
    p5 f7@-->|"Benchmark<br/>scores"| d4
    d2 -->|"Run files"| p6
    d3 -->|"Decision<br/>history"| p6
    reviewer -->|"Run choice,<br/>threshold, decisions"| p6
    p6 -->|"Run list,<br/>benchmark scores,<br/>review queue,<br/>evidence"| reviewer
    p6 -->|"Decision<br/>records"| d3
    d2 -->|"Run files"| p7
    d3 -->|"Decision<br/>history"| p7
    reviewer -->|"Export<br/>request"| p7
    p7 -->|"Consolidated<br/>records, decision log"| reviewer
    reviewer -->|"CSV file<br/>to preview"| p8
    p8 -->|"Column profile,<br/>suggested<br/>mapping"| reviewer
    gemini ~~~ madi2

    linkStyle default stroke-width:1.5px
    classDef store fill:none,stroke-width:2px
    class d1,d2,d3,d4 store
```

MaDI-Bench\* is MaDI-Bench drawn a second time to avoid long crossing lines. The pipeline operator is not drawn: they start processes 1 to 5 and the app but supply no data, and they receive only console output, such as ingestion's mapping precision, recall, and F1 against the gold mapping.

Benchmark inputs are MaDI-Bench's source tables, target schema, CLDR and GICS taxonomies, and gold schema mapping. They are read from the pinned copy in `data/raw/madi/`, which the DFD treats as part of MaDI-Bench. Process 1 (ingestion) reads the cached `data/normalized/schema_mapping.csv`. Only when that file is absent does it send up to 40 sample rows per source and the target schema to Gemini, then save the returned mapping. The cache serves only process 1, so the level-1 diagram does not draw it.

Processes 2 and 5 are the matching and evaluation containers. Matching hands its output to fusion as files in `data/matching/` (`membership.csv`, `pairs.csv`); the diagram draws that hand-off as a direct flow. With `just fusion-run` (`--clusters gold` by default), process 3 (fusion) reads MaDI-Bench's gold clusters in place of matching's cluster membership. Either way it reads the fusion gold labels, with which it tunes its rules and scores each run on the validation split (`scores.json` and `metrics.json`, which the API shows). It also reads two benchmark inputs: the GICS taxonomy, to map industry labels, and the raw source tables, only to tell normalization errors from unrecoverable ones. Process 5 (`tm-eval`) grades a fusion run or a matching membership with the benchmark's own scorer and writes the result to D4, `data/eval/`, without changing the run. D2 holds the runs process 3 writes, the run process 4 imports from MaDI-Bench's stored P1 output (a local clone), and the bundled `p1_sample` run.

Processes 6 to 8 run in the API, which the browser reaches through nginx. Each run needs `fused.csv`, plus `candidates.csv` for review; `membership.csv`, `scores.json`, and `run.json` are optional. `scores.json` contains benchmark accuracy, not per-value confidence. Process 6 computes confidence from source agreement, or uses a candidate `score` column when a run supplies one. The full contract and scoring rules are in the [API README](containers/api/README.md). Processes 4 and 6 to 8 also read the target schema bundled with the API ([companies_target_schema.json](containers/api/src/trustmerge_api/resources/companies_target_schema.json), a copy of MaDI-Bench's), which also supplies the attribute titles the reviewer sees. It is static reference data, so it is not drawn.

Review decisions are appended to `data/reviews/<run_id>.jsonl`, one line per action in the team's review format (`docs/shared_formats/review.schema.json`), and applied when assembling the queue and exports. A decision whose original fused value has changed stays in history but no longer applies. The consolidated CSV combines run data with applicable decisions without rewriting the run files; the decision-log download is the raw log, including superseded and stale decisions. CSV upload on the Sources screen (process 8) only previews columns and suggested mappings; it does not start ingestion or change a run.

## Application screenshots

These captures show the current app with the bundled 39-company `p1_sample`, an auto-accept threshold of **0.75**, and no saved review decisions.

### Inspect sources

The first step, **Upload sources**, shows loaded-source counts, reference column mappings, and target-schema coverage. Additional CSV files can be previewed before opening the selected run for review. Loaded-source mappings are reference metadata from the bundled MaDI inputs; uploaded-file previews come from the API.

![Sources screen showing the three loaded sources, reference column mappings, and target-schema coverage](docs/screenshots/sources.png)

### Review uncertain values

Compare candidate values, source evidence, and confidence before accepting a value, editing it, or marking it unresolved. The queue below includes a conflicting Air Canada record.

![Review screen showing status counts, the confidence threshold, the Air Canada review case, candidate values, and decision controls](docs/screenshots/review.png)

### Export with provenance

Inspect consolidated records and the selected value's provenance, then download the CSV and reviewer decision log. The records table scrolls within the page, so the capture shows part of the 39-company result. Strings such as `New JerseyTrenton, New Jersey` are preserved from the [bundled P1 output](containers/api/sample_data/runs/p1_sample/fused.csv).

![Export screen showing consolidated records, status highlights, selected-value provenance, and CSV and JSONL downloads](docs/screenshots/export.png)

To refresh the screenshots, follow the [local API instructions](containers/api/README.md#local-api-without-docker), replacing `TM_REVIEWS_DIR=../../data/reviews` in the startup command with `TM_REVIEWS_DIR="$(mktemp -d)"` to use an empty temporary directory. In another terminal, run `just frontend-dev` and open http://localhost:5173. Select `p1_sample` and set the threshold to `0.75`. Capture each screen at a 1440 px viewport width after it loads, without saving review decisions. Keep the images in `docs/screenshots/` in sync with the UI.

## Run the application

Requires Docker with Compose 2.20.0 or newer (the optional dependency in `docker-compose.yml` uses `required`, [added in 2.20.0](https://docs.docker.com/reference/compose-file/services/#long-syntax-1); tested with v5.0.2), Bash, and [just](https://just.systems/man/en/packages.html) 1.59.0, matching CI.
Project commands are defined in the root [justfile](justfile). Without just, use the plain Docker commands in
[Commands without just](#commands-without-just). If you already have uv, install just and list the
available recipes with:

```bash
uv tool install rust-just==1.59.0
just --list
```

Run these commands from the repository root or any subdirectory:

```bash
just app           # build and start the API on :9000 and the review app on :3000
just app-logs      # follow logs
just app-down      # stop
```

Running `just` or `just help` also lists the recipes.

Open http://localhost:3000 for the app and http://localhost:9000/docs for the API. A 39-entity sample of the MaDI-Bench P1 output ships with the API, so the app works from a clean clone. `just app` starts only the API and frontend; `just run` runs the pipeline first ([Run the whole pipeline](#run-the-whole-pipeline)).

## Call the API

The API is a FastAPI service. With the app running (`just app`), its base URL is http://localhost:9000, its interactive documentation is at http://localhost:9000/docs, and its OpenAPI schema is at http://localhost:9000/openapi.json. The [API README](containers/api/README.md#endpoints) lists every endpoint and its parameters. Requests and responses are JSON, except the CSV upload and the two downloads (CSV and JSON Lines). The endpoints that sort values into auto-accepted, needs review, and unresolved take an optional `threshold` between 0 and 1; the default is 0.75.

The examples use `p1_sample`, the 39-company sample run that ships with the API, so they work from a clean clone. The responses below were recorded on 2 November and are shortened where marked.

```bash
curl -s localhost:9000/api/health
# {"status":"ok","version":"0.1.0","runs":1}      runs counts the runs found, 1 on a clean clone

curl -s localhost:9000/api/runs                 # the runs found, with their entity and value counts
curl -s localhost:9000/api/runs/p1_sample       # counts per status and attribute, sources, benchmark scores
```

The model's predictions are the fused values with their confidence. The review queue returns the values below the threshold, least confident first:

```bash
curl -s "localhost:9000/api/runs/p1_sample/cells?status=needs_review&limit=1"
```

```json
{
  "total": 230,
  "offset": 0,
  "limit": 1,
  "items": [
    {
      "cell_id": "4bc660e7b4.name",
      "entity_name": "Air Canada",
      "attribute": "name",
      "fused_value": "Air Canada",
      "confidence": 0.4,
      "auto_status": "needs_review",
      "evidence": "1 of 3 sources agree with the selected value. Sources give 3 different values.",
      "options": [
        {"value": "Air Canada", "sources": ["forbes"], "support": 1, "is_selected": true},
        {"value": "Pixar Canada", "sources": ["dbpedia"], "support": 1, "is_selected": false},
        {"value": "Bell Canada", "sources": ["fullcontact"], "support": 1, "is_selected": false}
      ]
    }
  ]
}
```

(Shortened: each item and option has more fields; `/docs` shows them all.) A reviewer's decision is recorded with a POST, which appends it to `data/reviews/p1_sample.jsonl`:

```bash
curl -s -X POST localhost:9000/api/runs/p1_sample/decisions \
  -H 'Content-Type: application/json' \
  -d '{"cell_id": "4bc660e7b4.name", "action": "accept", "reviewer": "demo"}'
# 201 Created: {"decision_id":"1","cell_id":"4bc660e7b4.name","action":"accept","value":"Air Canada",
#               "previous_value":"Air Canada","fusion_decision":"review","reviewer":"demo",...}   (shortened)
```

The log is append-only, so this demo decision stays: the app and the exports show it from then on. `data/reviews/` is ignored by Git; to remove the decision, delete `data/reviews/p1_sample.jsonl`, if it holds no decisions you want to keep.

`action` is `accept`, `edit`, or `unresolved`. Accept takes the fused value or a value some source gives; any other value needs `edit`, and the API answers 422 otherwise. The consolidated records and the decision log download as files:

```bash
curl -s -o p1_sample.csv localhost:9000/api/runs/p1_sample/export.csv   # status, confidence, and sources per value
curl -s localhost:9000/api/runs/p1_sample/decisions.jsonl               # the decision log
```

## Run the whole pipeline

From the root of a Git clone, with Git available and Docker running:

```bash
just run
```

The recipe runs these stages in order, stopping if any command fails:

1. Ingestion rewrites `data/normalized/` from the pinned MaDI-Bench inputs ([Run ingestion](#run-ingestion)).
2. Matching trains one Splink model per pair of sources and writes clusters to `data/matching/` ([matching README](containers/matching/README.md)). It peaks at about 8 GiB of memory, so give Docker Desktop 12 GB or more.
3. Fusion uses matching's clusters (`--clusters pipeline`) and the tuned rules on the 100 validation companies, writing `data/runs/<run_id>/` ([fusion README](containers/fusion/README.md)). Fusion chooses a unique run ID, so repeated runs can start in the same minute.
4. The API and web server start without rerunning batch dependencies. The command waits for the API to be healthy and the web server to be running, then prints their URLs. Open http://localhost:3000 and select the newly generated run in the run selector; API docs are at http://localhost:9000/docs. Fusion prints its exact `run_id=` in the terminal and saves it in the run folder's `run.log`. Selection stays in the app so the launcher does not guess which concurrent run is yours from the newest folder.

The launcher enables the `pipeline` and `matching` profiles so Compose can resolve the service definitions, while `--no-deps` keeps each stage explicit. Stage logs appear in the terminal. Fusion saves its own `run.log` and `manifest.json` in the run folder, and matching saves its manifest in `data/matching/`. The Git commit is passed to matching and fusion, with `-dirty` appended when the working tree differs. DVC recording is a separate step.

Record generated runs explicitly. If you need the shared runs, restore them with `just data-pull` **before** running the pipeline. Then:

```bash
just data-record              # check shared data and run completeness, then update the pointer
just data-push                 # needs the team key; upload before pushing the Git pointer
git add data/runs.dvc          # commit this pointer with the corresponding changes
```

`just data-record` requires installed DVC (`just dvc-setup`) and checks individual DVC entries before updating the pointer. It allows added or modified outputs, but stops for missing cache entries or deleted, renamed, or unknown entries in either committed or uncommitted changes. If shared data is missing, back up new local run folders **outside `data/runs/`**, run `just data-pull`, restore the backed-up complete run folders, and retry `just data-record`. If the local `data/runs.dvc` was already rewritten to omit shared runs, restore that pointer from a trusted Git commit before pulling.

It also refuses a fusion folder containing `run.log` without its completion manifest, `manifest.json`; imported runs without `run.log` are allowed. After a failed fusion run, inspect the incomplete folder and manually remove it or move it outside `data/runs/` before recording. Cleanup is manual. See [Data versioning](#data-versioning) for setup.

`just run` is the full MS2 pipeline. The oracle comparison is intentionally separate: run `just ingest` to refresh normalized inputs, `just fusion-run` to measure fusion alone with the benchmark's gold clusters, and `just app` when you need the review app. The gold clusters are not a perfect oracle: some also hold records of other companies ([evidence](docs/evidence/ms2-run/README.md#gold-clusters-are-not-clean)). Matching's output, `data/matching/`, is not versioned with DVC yet, so a pipeline run's `manifest.json` records the sha256 of the `membership.csv` it read. `just match` reruns matching alone on the committed `data/normalized/`, and `just eval-run matching --membership /data/matching/membership.csv` grades its clusters.

The equivalent commands without just, stopping at the first failure:

```bash
(
set -e
export COMPOSE_PROFILES=pipeline,matching
export GIT_SHA="$(git rev-parse HEAD)"
if [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc')" ]; then
    export GIT_SHA="$GIT_SHA-dirty"
fi
docker compose run --rm --build --no-deps -T ingestion
docker compose run --rm --build --no-deps -T matching
docker compose run --rm --build --no-deps -T fusion fusion-run --method tuned --split validation --clusters pipeline
docker compose up --build -d --no-deps --wait api frontend
)
```

Without active batch profiles, a plain `docker compose up` starts only the API and web server, like `just app`. Compose still supports its optional batch profiles, but the sequential commands above enforce stage success before app startup.

The simplified `just run` was verified on 2026-10-20, producing `20261020-2313_tuned_validation_pipeline`. This run used base commit `652b07d` plus the uncommitted PR working-tree changes before they were committed; its manifest therefore records `652b07dfd7804a009d51e3706d990dcd781982d3-dirty`. Its [console output](docs/evidence/ms2-docker/simple-run/console.log) records the sequential batch jobs and healthy app startup; the [run manifest](docs/evidence/ms2-docker/simple-run/manifest.json) records pipeline clusters, input hashes, and Git provenance. The API served the new run, the frontend responded, and `data/runs.dvc` stayed unchanged.

The historical evidence uses the earlier launcher: it accepted `just run pipeline` or `just run` for gold clusters, collected stage logs and timings, and attempted automatic DVC recording. [docs/evidence/ms2-run](docs/evidence/ms2-run/README.md) records two real gold-cluster runs from 10/19 and a failure check. [docs/evidence/ms2-matching](docs/evidence/ms2-matching/README.md) adds matching, fusion on matching's clusters, and `tm-eval` run natively with each container's locked environment. The earlier Docker evidence below also predates this simplification; its commands, logs, and screenshots describe that earlier launcher.

### Verified Docker run and evaluation

On 2026-10-20, the earlier launcher's `just run pipeline` completed run `20261020-2237_tuned_validation_pipeline` on commit `56943031e260f98c7f22656d635098c8e28ece00`. It ran ingestion, matching, and fusion in Docker, then started the API and review app. The images built in 70 seconds; pipeline and app startup took another 85 seconds. The saved [stage timings](docs/evidence/ms2-docker/logs/stages.txt), [Compose status](docs/evidence/ms2-docker/logs/compose-ps.txt), and [container logs](docs/evidence/ms2-docker/logs/) record the run:

| Stage | Result | Duration |
|---|---|---|
| Ingestion | Exited 0 | 16.8 s |
| Matching | Exited 0 | 36.6 s |
| Fusion | Exited 0 | 11.8 s |
| API | Running and healthy | |
| Frontend | Running | |

Both outputs were then graded in Docker on the validation split:

```bash
just eval-run matching --membership /data/matching/membership.csv
just eval-run fusion --run /data/runs/20261020-2237_tuned_validation_pipeline
```

Matching achieved **precision 0.9677, recall 0.8060, and pair F1 0.8795** over **948 labelled pairs** ([evaluation JSON](docs/evidence/ms2-docker/eval/matching_membership_validation.json)). Fusion achieved **0.7748 accuracy over all gold values**, covering **96 of 100 validation companies**; the evaluator agrees with the run's own scores ([evaluation JSON](docs/evidence/ms2-docker/eval/20261020-2237_tuned_validation_pipeline_validation.json)). These reproduce the earlier native-run results.

![Terminal screenshot of just run pipeline: ingestion, matching, and fusion exited 0, the API is healthy, and the frontend is running](docs/screenshots/running-containers.png)

*A later successful Docker rerun, `20261020-2254_tuned_validation_pipeline`, on commit `37a3858`: ingestion, matching, and fusion exited 0, and the API and frontend are running. The logs and evaluation results linked above are from run `20261020-2237_tuned_validation_pipeline`.*

The [run manifest](docs/evidence/ms2-docker/results/manifest.json) records the code commit, data versions, parameters, and input hashes; [metrics.json](docs/evidence/ms2-docker/results/metrics.json) preserves the fusion results. The evaluation JSONs record the same base commit with a `-dirty` suffix for the working tree at grading time. Evidence files are copied from `data/logs/`, `data/eval/`, and the run folder, with only trailing whitespace removed from text logs, so they remain inspectable in GitHub without a DVC pull.

### Earlier gold-cluster run captures

The earlier run's [Compose status](docs/evidence/ms2-run/compose-ps.txt) and [Docker image list](docs/evidence/ms2-run/docker-images.txt) preserve the container and image details from 10/19.

![Review screen of fusion run 20261019-1742_tuned_validation_gold, searched for Qualcomm: the city conflict between San Diego from FullContact and CaliforniaSan Diego from DBpedia, each with half of the sources; San Diego is chosen with confidence 0.50, below the 0.75 auto-accept threshold](docs/screenshots/review-fusion-run.png)

*Review screen of the fusion run `20261019-1742_tuned_validation_gold` (http://localhost:3000/runs/20261019-1742_tuned_validation_gold/review), with the queue searched for Qualcomm, the company traced in the [evidence](docs/evidence/ms2-run/trace-qualcomm.md), and its city conflict open.*

## Early results and next steps

**Validation split, tuned rules, MaDI-Bench `062058d`, gold v2.** The rules are chosen on the same 100 companies, so these numbers are in-sample; the test split is run once, at the end, with rules and thresholds frozen. The gold clusters are an oracle that measures fusion alone; matching's clusters measure the whole pipeline. Details are in the [10/19 run evidence](docs/evidence/ms2-run/README.md#results) (gold clusters, with the error analysis) and the [matching evidence](docs/evidence/ms2-matching/README.md) (main after PRs #16 and #17).

| Measure | Gold clusters | Matching's clusters |
|---|---|---|
| Fused values graded against the gold labels | 614 | 614 (96 of the 100 companies have a cluster) |
| Accuracy | **0.873** (95 % CI 0.846 to 0.898); the benchmark's own scorer agrees | **0.775** |
| Best possible with these candidates (gold value among them) | 0.904 | 0.805 |
| Accuracy per attribute | name 0.97, country 0.96, founded 0.96, assets 0.88, revenue 0.80, city 0.77, industry 0.73, key people 1.00 (14 values) | name 0.93, country 0.90, assets 0.84, revenue 0.77, industry 0.72, key people 0.69, founded 0.63, city 0.51 |
| Auto-accepted at the app's default threshold, 0.75 | 118 of 614 graded values (19.2 %), 2 of them wrong (1.7 %, upper 95 % bound 5.2 %) | 136 (22.1 %), 4 wrong (2.9 %, upper 95 % bound 6.6 %) |
| Auto-accepted at 0.80 | 46 (7.5 %), none wrong | 47 (7.7 %), 1 wrong |
| Strict rule of the [team guide](docs/team_guide.md): upper 95 % bound on the error within 1 % | No threshold qualifies (nor at 2 % or 5 %), so the engine's own decisions accept nothing | No threshold qualifies |

Matching alone, graded by `tm-eval` on MaDI-Bench's 948 labelled validation pairs: precision 0.968, recall 0.806, F1 0.879 (Forbes–DBpedia 0.919, Forbes–FullContact 0.861). The gold-cluster numbers are from main ([evidence](docs/evidence/ms2-matching/README.md#fusion-on-matchings-clusters)); the 10/19 run auto-accepted 117 values, one fewer, before PR #17 changed how names, countries, and cities are compared for agreement.

Confidence is the smoothed share of sources that agree with the fused value. On the gold clusters it already separates good values from doubtful ones: values on which all sources agree (two or three of them) are 97 to 100 % correct, and values that only one source gives are 85 % correct. Matching costs about 10 points of accuracy, mostly on the attributes only some sources give (city, founded, key people), where a missing or wrong link removes or replaces the right value. But 100 validation companies are too few to prove a 1 % error rate: even 46 accepted values with no mistakes leave an upper bound of 6.3 %. Most remaining errors are values no source gets right (51 of 78) and choices among the candidates (22).

Next, for MS3, besides the [deliverables above](#milestone-3-deliverables), the modeling work in the [project plan](docs/plan.md#7-roadmap-after-ms2) and the [decision log](docs/decisions.md):

- **Matching recall**: the Splink matcher misses about one in five labelled matches (recall 0.806), and four validation companies get no cluster. Tune its blocking and cutoff on the validation pairs, and pass its match probabilities to fusion, which reads `pairs.csv` but does not use them yet.
- **Calibrated confidence**: a logistic regression on candidate features (agreement, source, recency, value validity, match probability), calibrated out-of-fold on validation, replaces the agreement share. The API already uses a candidate `score` column as the confidence when a run supplies one.
- **Jev comparison** (being considered, [decision 13](docs/decisions.md)): fuse the validation companies with Jev, pinned to OpenRouter's `typesafe/jev-1.13-20260917` ([team guide](docs/team_guide.md)), graded by `tm-eval` like every other method, with its cost and latency recorded.
- **Versioning**: track `data/matching/`, `data/eval/`, and the review decisions in `data/reviews/` with DVC, as `data/runs/` already is.
- Done since the 10/19 run: the matching container (PR #16) and the evaluation container `tm-eval` (PR #17), whose scorer gives the same accuracy as fusion's; and the engine and the API now group equal values the same way.

## Run ingestion

From the repo root, with Docker running:

```bash
just ingest    # build the ingestion image, then map, normalize, and write data/normalized
```

`just ingest` runs the one-shot `ingestion` Compose service. It is in the `pipeline` profile, so `just app` does not start it. The service mounts `data/` at `/data` and `data/raw` read-only, runs `cli.py`, and exits nonzero when a step fails. The container runs as uid 1000, like the course containers. Docker Desktop on macOS and Windows handles file ownership itself; on a Linux host, `data/normalized/` must be writable by uid 1000, which it is when your own uid is 1000 (check with `id -u`).

The default input is the Companies `base` dataset. Results appear in `data/normalized/`: 10,085 DBpedia, 2,000 Forbes, and 1,931 FullContact records, plus `sources.json` and `manifest.json` (see [Data versioning](#data-versioning)). The saved `schema_mapping.csv` lets teammates rerun ingestion without Gemini credentials, so the Compose service passes none. An incompatible cached mapping fails validation; rerunning schema matching requires GCP credentials and the ingestion development shell (`containers/ingestion/docker-shell.sh` with `GOOGLE_APPLICATION_CREDENTIALS` set). See the [ingestion README](containers/ingestion/README.md) for setup and normalization details.

Raw MaDI inputs, normalized CSVs, and the mapping are intentionally tracked in Git so a checkout is usable. Regenerate and commit affected CSVs with normalization changes. Other generated artifacts remain ignored. Input provenance and the pinned MaDI revision are recorded in [SOURCE.md](data/raw/madi/SOURCE.md).

## Data versioning

Git versions the inputs and the normalized tables, which are small and needed from a clean clone. DVC versions generated outputs, starting with `data/runs/`.

| What | Versioned with | Notes |
|---|---|---|
| `data/raw/madi/` | Git | MaDI-Bench inputs copied unchanged from commit `062058d09c8abd97026e6d4e9908b433753f58d3` ([SOURCE.md](data/raw/madi/SOURCE.md)) |
| `data/normalized/*.csv` | Git | The normalized source tables and the cached `schema_mapping.csv`, rewritten by `just ingest` |
| `data/normalized/manifest.json` | Git | Written by ingestion: the container, `code_version` from its `pyproject.toml`, the MaDI-Bench and PyDI commits, whether the schema mapping was `cached` or `generated` (with the Gemini model set in `cli.py`), and the path and sha256 of every file ingestion read and wrote |
| `data/normalized/sources.json` | Git | Per-source `date_published`, `coverage_start`, and `coverage_end`, in the format fusion reads ([team guide](docs/TrustMerge_Team_Guide.pdf), section 5.2) |
| `data/runs/` | DVC (`data/runs.dvc`) | Fusion runs from `just run` and the imported `p1_stored` from `just import-p1`. Record complete runs explicitly with `just data-record`, upload with `just data-push`, then commit the pointer. `just data-pull` restores the runs without rerunning the pipeline or cloning MaDI-Bench |
| `data/matching/`, `data/eval/`, and the reviewer decision logs | Not yet (DVC next) | Matching and evaluation write them now; each output records its own version (below). Track each top-level folder with `dvc add data/<name>`. Snapshot the decision logs before a milestone or retraining, since the app appends to them continuously |

`manifest.json` and `sources.json` have no timestamps and sorted keys, so rerunning `just ingest` on the same inputs writes byte-identical files and `git diff data/normalized` shows only real changes. `just ingestion-test` fails when the committed manifest no longer matches the committed files. Commit `data/normalized` after `just ingest`.

`sources.json` comes from each source's `<source>_metadata.json` (schema.org `datePublished` and `temporalCoverage`). All three Companies sources have both fields. `trust` is always `null`: it is an optional user preference that the metadata does not hold. A missing metadata file or field is written as `null`, not guessed. `date_published` is the benchmark's release date (2016-06-09 for all three), not the date of the values; fusion uses `coverage_end` as each source's date.

DVC pointers are top-level only: Git keeps `data/<name>.dvc` visible (for example `data/runs.dvc`, or a future `data/matching.dvc`), but not pointers inside a folder such as `data/runs/<run_id>.dvc`. Track a whole output folder; DVC's cache stores each unchanged file once. The default remote `storage` is committed in `.dvc/config`: `gs://trustmerge-dvc/dvc`, a private bucket in GCP project `trustmerge` (`us-central1`). Pushing and pulling need the team service-account key for `trustmerge-service-account@trustmerge.iam.gserviceaccount.com`; ask a teammate for it. In a new checkout:

```bash
just dvc-setup                          # install DVC 3.67.1; the remote is already configured
dvc remote modify --local storage credentialpath /path/to/key.json
just data-pull                          # download DVC-tracked data, such as data/runs
just data-status                        # local changes, then what differs from the remote
```

To track a new output folder, or record a changed one, add it, upload the data, then commit and push the pointer:

```bash
dvc add data/matching && git add data/matching.dvc
just data-push                          # upload before pushing the commit, so the pointer never refers to missing data
```

`--local` writes the key's path to `.dvc/config.local`, which Git ignores; keep the key itself outside the repo and never commit it. Exporting `GOOGLE_APPLICATION_CREDENTIALS` with the key's path also works. `just dvc-setup` installs `dvc` as a uv tool, like `just`; if it is not on your PATH, run `"$(uv tool dir --bin)/dvc"` instead. Without a default remote, `just data-push`, `data-pull`, and `data-status` stop with a message saying how to set one. DVC is not part of `just setup` or CI.

`just data-push`, `data-pull`, and `data-status` default `GRPC_VERBOSITY` to `ERROR` to suppress gRPC transport info messages, including the repeated fork-handler notices. Errors remain visible. To enable info logging for debugging, run `GRPC_VERBOSITY=INFO just data-push` (or the corresponding pull/status command).

| Container | Reads | Version recorded in |
|---|---|---|
| ingestion | `data/raw/madi/use cases/companies/base/input/` and the cached `data/normalized/schema_mapping.csv` | `data/raw/madi/SOURCE.md` and `data/normalized/manifest.json` |
| matching | `data/normalized/*.csv` and, from `data/raw/madi/`, the target schema | `data/matching/manifest.json`: library versions, settings (cutoff, minimum pair probability, seed, sample size), the Git commit (`GIT_SHA`, set by `just run` and `just match`), and the sha256 of every input and of `membership.csv`, `pairs.csv`, and `metrics.json` (not the saved models). `metrics.json` records the blocking. A fusion run on these clusters records the sha256 of the `membership.csv` and `pairs.csv` it read |
| fusion | `data/normalized/*.csv`, `sources.json`, and, from `data/raw/madi/`, the gold clusters, the gold labels, the GICS taxonomy, and the raw source tables (only to classify errors); with `--clusters pipeline` (as used by `just run`), matching's `data/matching/membership.csv` replaces the gold clusters | A `manifest.json` in each run folder ([team guide](docs/team_guide.md), section 5.6): code version, Git commit, MaDI-Bench commit and gold version, split, method, clusters, parameters, and the sha256 of every normalized input. The run folders are versioned through `data/runs.dvc` |
| evaluation | A run folder (`fused.csv`, `membership.csv`) or a `membership.csv`, and the MaDI-Bench gold in `data/raw/madi/` | Each result in `data/eval/` records the evaluation version, the MaDI-Bench commit, the Git commit, and the sha256 of every input |
| api | Stored fusion runs and its own reviewer decisions under `data/`, plus a bundled P1 sample run committed with its code; the [API README](containers/api/README.md) has the layout | Not recorded by the API itself: it serves whichever run folders exist. `data/runs/`, which holds the fusion and imported runs, is tracked by DVC; the decision logs are not yet. Its code, the sample, and its dependencies are fixed by the Git commit and `containers/api/uv.lock` |
| frontend | Nothing from `data/`; it calls the API | The Git commit, `package-lock.json`, and the API contract snapshot `containers/frontend/openapi.json` |

## Import the stored P1 fusion run

The committed MaDI subset contains inputs. To obtain upstream's stored outputs, create a separate clone under the ignored `data/upstream/` directory and check out the same pinned revision:

```bash
git clone --filter=blob:none --no-checkout https://github.com/wbsg-uni-mannheim/MaDI-Bench.git data/upstream/madi
git -C data/upstream/madi sparse-checkout set "use cases/companies/base/output"
git -C data/upstream/madi checkout --detach 062058d09c8abd97026e6d4e9908b433753f58d3
just import-p1 data/upstream/madi
```

This writes `data/runs/p1_stored/`, which the app can load. The import requires Docker Compose. You can also supply the path through the environment: `MADI_DIR=data/upstream/madi just import-p1`.
Relative import paths are resolved from the repository root. Quote paths that contain spaces,
for example `just import-p1 "/path/to/MaDI Bench"`.

The imported run is versioned with DVC, so teammates with the service-account key can run `just data-pull` instead. After a reimport changes it, run `just data-record` and `just data-push`, then commit `data/runs.dvc`. Fusion runs share the folder and the pointer, so `just data-record` records both. `just data-pull` restores `data/runs/` to the pushed version and can replace run folders that were never added, so record and push the runs you want to keep first.

## Develop inside a container

Every part can be developed without installing Python, uv, Node or just. You need Git, a Bash terminal, and Docker:

- **macOS:** Docker Desktop. Matching needs 12 GB of memory or more under *Settings → Resources*.
- **Windows:** Docker Desktop with the WSL 2 backend, and a WSL terminal. Turn on *Settings → Resources → WSL integration* for your distribution, and clone the repository inside WSL rather than onto `C:\`, where file access from containers is slow. For matching, give WSL 12 GB of memory or more with `memory=12GB` under `[wsl2]` in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`.
- **Linux:** Docker Engine with your user in the `docker` group (not `sudo`, rootless Docker or Podman, which map file ownership differently), or Docker Desktop.

Each container has a `docker-shell.sh` that builds a development image (the part's image plus its test tools) and opens a shell in it. Run it from any folder:

| Part | Start the shell | Container (to attach an editor) | In the shell | Python interpreter | Port |
|---|---|---|---|---|---|
| API | `containers/api/docker-shell.sh` | `trustmerge-api-dev` | `uvicorn_server`, `pytest`, `ruff check .` | `/.venv/bin/python` | 9000 |
| Frontend | `containers/frontend/docker-shell.sh` | `trustmerge-frontend-dev` | `npm run dev -- --host`, `npm test`, `npm run build` | none (Node 22) | 5173 |
| Ingestion | `containers/ingestion/docker-shell.sh` | `trustmerge-ingestion-dev` | `python cli.py`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Matching | `containers/matching/docker-shell.sh` | `trustmerge-matching-dev` | `python cli.py`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Fusion | `containers/fusion/docker-shell.sh` | `trustmerge-fusion-dev` | `fusion-run`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Evaluation | `containers/evaluation/docker-shell.sh` | `trustmerge-evaluation-dev` | `tm-eval ...`, `pytest -q` | `/home/app/.venv/bin/python` | |

The shell starts in `/repo/containers/<part>`. The whole repository is mounted at `/repo`, so edits on your computer and in the container are the same files, and the repository's `data/` folder is also at `/data`, where the pipeline steps read and write by default. `data/raw` and the repository's `.git` and `.githooks` folders are read-only in the container, so commit from your computer. Leaving the shell with `exit` stops and removes the container. Arguments run a one-off command instead of a shell, for example `containers/fusion/docker-shell.sh pytest -q`; ingestion and matching pass their arguments to Python, as in `containers/matching/docker-shell.sh -m pytest -q`. The scripts build for your machine's processor; `PLATFORM=linux/amd64 containers/fusion/docker-shell.sh` builds for Intel, like the course VM, which is emulated and slower on ARM machines.

Code changes need no rebuild. Save a file and rerun the command in the open shell; `uvicorn_server` and `npm run dev` reload on their own. From another terminal on your computer, or from a coding agent such as Claude Code, run a command in the open shell with `docker exec`, for example `docker exec trustmerge-fusion-dev pytest -q`. The script itself rebuilds the image only when the Dockerfile or the dependencies change. The Compose app (`just app`) is different: it runs the code copied into its images, so it picks up code changes only when you run `just app` again.

To work on the API and the frontend together, start `uvicorn_server` in the API shell and `npm run dev -- --host` in the frontend shell, then open http://localhost:5173. The frontend's dev server forwards `/api` to the API shell. The API shell uses port 9000, so stop the Compose app (`just app-down`, or the command below) before opening it. Several parts can be open at once, each in its own terminal and attached window; only one container at a time can use port 9000 or 5173.

### Connect an editor

Any editor works, including PyCharm: edit on your computer, where the container sees each change right away, and run commands in the shell.

For autocomplete, debugging and running tests from the editor, VS Code and Cursor can connect to a running shell. Open the part's shell in a terminal first, for example `containers/api/docker-shell.sh`, and leave it open, because the container only exists while the shell runs. Then:

1. Install the **Dev Containers** extension (`ms-vscode-remote.remote-containers`). This is needed once.
2. Run **Dev Containers: Attach to Running Container...** from the command palette (`Ctrl+Shift+P`, or `Cmd+Shift+P` on macOS) and pick the part's container from the table above, such as `trustmerge-api-dev`. You can also attach from the **Remote Explorer** sidebar, under **Dev Containers**. A new window opens inside the container; the first attach to each new shell can take a minute while VS Code installs its server there.
3. Open the part's folder, such as `/repo/containers/api` (**File → Open Folder**), so the editor's test runner uses that part's settings.
4. Install the Python extension in that window with **Install in Container**.
5. Run **Python: Select Interpreter**, choose **Enter interpreter path**, and enter the interpreter from the table above.

For the frontend, skip steps 4 and 5: VS Code's built-in TypeScript support works in the container.

The window works inside the container, as over SSH but without an SSH server: its terminal, autocomplete, debugger and test panel all use the container's tools. Edits you make there are saved to your clone, because `/repo` is your clone mounted into the container. Files saved anywhere else in the container are lost when the shell exits. To skip steps 3 and 4 next time, run **Dev Containers: Open Attached Container Configuration File** while attached and save the folder and extensions, as here for the API. VS Code keeps the file for that image:

```json
{
  "workspaceFolder": "/repo/containers/api",
  "extensions": ["ms-python.python"]
}
```

Commit from a window on your computer, not the attached one: `.git` is read-only in the container, and most images do not include Git. Leaving the shell with `exit`, or closing its terminal, stops the container and disconnects the window.

### Commands without just

The `just` recipes run on your computer. Without just, use these commands from the repository root. Where the recipes mark `GIT_SHA` with `-dirty` because the working tree has uncommitted changes, these commands record the plain commit. The DVC recipes (`just dvc-setup`, `just data-*`), `just import-p1` and the Git hooks still need just and uv on your computer.

| Recipe | Command |
|---|---|
| `just app` | `docker compose up --build -d api frontend` |
| `just app-logs` | `docker compose logs -f api frontend` |
| `just app-down` | `docker compose --profile pipeline --profile matching down` |
| `just ingest` | `docker compose run --rm --build -T ingestion` |
| `just match` | `GIT_SHA="$(git rev-parse HEAD)" docker compose --profile pipeline run --rm --build --no-deps -T matching` |
| `just fusion-run` | `docker compose --profile pipeline run --rm --no-deps fusion fusion-run --method tuned --split validation --clusters gold` |
| `just eval-run fusion --run /data/runs/<run_id>` | `GIT_SHA="$(git rev-parse HEAD)" docker compose --profile eval run --rm --build --no-deps evaluation tm-eval fusion --run /data/runs/<run_id>` |
| `just api-check`, `just fusion-test`, ... | The part's script with its checks, as in `containers/api/docker-shell.sh bash -c "pytest && ruff check . && ruff format --check ."` |
| `just frontend-check` | `containers/frontend/docker-shell.sh bash -c 'npm test && npm run build && g=$(mktemp) && npx --no openapi-typescript openapi.json --output "$g" && diff -u src/api/schema.d.ts "$g"'` |

`just run` runs the pipeline and then starts the app:

```bash
export COMPOSE_PROFILES=pipeline,matching GIT_SHA="$(git rev-parse HEAD)"
docker compose run --rm --build --no-deps -T ingestion
docker compose run --rm --build --no-deps -T matching
docker compose run --rm --build --no-deps -T fusion fusion-run --method tuned --split validation --clusters pipeline
docker compose up --build -d --no-deps --wait api frontend
```

`just openapi` refreshes the frontend's copy of the API contract and its TypeScript types:

```bash
containers/api/docker-shell.sh python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > containers/frontend/openapi.json
containers/frontend/docker-shell.sh npm run gen:api
```

## Development and checks

Local Python development uses Python 3.12 and uv. Frontend development uses Node 22 and npm. To skip installing them, use the container shells in [Develop inside a container](#develop-inside-a-container). Run these commands from the repo root:

```bash
just setup          # install the dependencies of every container and the frontend
just check          # run the same checks as CI
just hooks-install  # optionally enable the repository's Git hooks in this checkout
```

The root `justfile` defines the checks shared by GitHub Actions and the hooks:

| Command | Purpose |
|---|---|
| `just ingestion-test` | Offline ingestion tests, including `& Co.` name handling and cached mapping validation |
| `just api-test` | API tests with coverage |
| `just api-lint` / `just api-format-check` | API Ruff lint and formatting checks |
| `just api-shell` | Open the API container's development shell (`containers/api/docker-shell.sh`); run `uvicorn_server` inside for hot reload |
| `just matching-test` | Matching tests (small made-up sources and the committed benchmark schema) |
| `just fusion-test` | Fusion tests (benchmark-equivalence tests run when a full MaDI-Bench clone is present) |
| `just eval-test` | Evaluation tests (use the committed benchmark gold) |
| `just eval-run fusion --run /data/runs/<run_id>` | Grade a run in Docker; writes `data/eval/<run_id>_validation.json` (`just eval-run matching --membership ...` grades matching) |
| `just fusion-run` | Run fusion alone with gold clusters by default in Docker into `data/runs/`; pass options after the command, e.g. `just fusion-run --method naive --split validation --clusters gold` (see the [fusion README](containers/fusion/README.md)) |
| `just frontend-dev` | Install frontend dependencies and start Vite on :5173; requires the API on :9000 |
| `just frontend-test` / `just frontend-build` | Frontend tests, TypeScript checks, and production build |
| `just frontend-contract-check` | Check that generated frontend API types match the OpenAPI snapshot |
| `just openapi` | Refresh the OpenAPI snapshot and frontend types after API contract changes; requires frontend dependencies |
| `just dvc-install` | Install the pinned DVC release as a uv tool |
| `just dvc-setup [remote]` | Install DVC, run `dvc init` if needed, and optionally set the default remote |
| `just data-record` | Check for missing shared data and incomplete fusion runs, then update `data/runs.dvc`; upload separately with `just data-push` |
| `just data-push` / `just data-pull` / `just data-status` | Upload, download, or compare DVC-tracked data with the default remote; fail with a hint when none is set |
| `just ingest` | Build the ingestion image and rewrite `data/normalized` through the Compose `ingestion` service |
| `just run` | Run ingestion, matching, and fusion sequentially with matching's clusters, then start the API and app; record DVC outputs separately |
| `just compose-check` | Check that `docker-compose.yml` parses with and without the `pipeline` profile; part of `just check` and CI |
| `just` or `just --list` | List available recipes |

For local API startup, follow the [API README](containers/api/README.md).

After editing a README diagram, check GitHub's rendered preview in both light and dark mode. The diagram layouts depend on statement order and hand-wrapped labels, so a small wording change can move or overlap labels.

The optional hooks give local feedback using these recipes. Pre-commit checks staged changes for whitespace errors and conflict markers, then runs API Ruff checks when API files are staged. Ruff checks the working tree; it does not stage or fix files. Pre-push runs the full `just check` suite against the current working tree, including uncommitted edits, rather than isolating the commits being pushed. Install all dependencies with `just setup` first. CI validates the committed code, including the API contract; Claude PR review stays in GitHub Actions.

`just hooks-install` sets the repository's local `core.hooksPath` to `.githooks` and refuses to replace a different hooks path or existing custom hooks. To disable these hooks, run `git config --local --unset core.hooksPath`.
Hooks require `just` on the PATH used by Git, including when Git runs through an IDE or GUI client.

For new or changed Python functions, prefer type hints on parameters and return values, especially shared data structures. Keep DataFrame column and missing-value validation explicit. Python static type checking is not yet part of CI.

Claude reviews non-draft PRs for correctness, security, performance, Python type hints, and test integrity. Missing or imprecise type hints are advisory; demonstrated correctness or contract bugs can be blocking. Its performance pass is a static review, with findings tied to workload and evidence. The [reviewer guide](docs/pr-reviewer.md) explains the checks and how to request another review; a human review is still required before merging.

Authoring agents must follow the [PR review loop in AGENTS.md](AGENTS.md#pull-request-review-loop). The [reviewer guide](docs/pr-reviewer.md#review-until-convergence) explains completion criteria and pending cases.
