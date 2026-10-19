# TrustMerge: Knowing When to Trust the Merge

AC215 Fall 2026 project by Niloofar Karimi, Lily Nguyen, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree. TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence. Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values and their sources. The goal is to raise the share of values accepted automatically while keeping the error rate of accepted values below a chosen tolerance.

Ingestion (which also normalizes the source tables), the API, and the review app are implemented. Matching, fusion, and evaluation are scaffolds. The app currently reads stored fusion runs and uses source agreement for confidence; see the [API README](containers/api/README.md) for the scoring rules.

## Repository layout

| Path | Content |
|---|---|
| `justfile` | Project commands for running the app, tests, API generation, and P1 imports (`just --list`) |
| `containers/ingestion` | Schema matching, PyDI normalization, and one cleaned CSV per source; ingestion and normalization share this one container ([README](containers/ingestion/README.md)) |
| `containers/matching`, `containers/fusion`, `containers/evaluation` | Scaffolds for the remaining pipeline stages |
| `containers/api` | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | React review app ([README](containers/frontend/README.md)) |
| `data/raw/madi/` | Committed MaDI-Bench inputs at the team-pinned revision ([provenance](data/raw/madi/SOURCE.md)) |
| `data/normalized/` | Committed source CSVs and the cached schema mapping |
| `data/runs/<run_id>/` | Local fusion runs read by the API; ignored by Git |
| `data/app_state/<run_id>/` | Append-only reviewer decision logs; ignored by Git |
| `docs/` | [Project plan](docs/plan.md), [team guide (PDF)](docs/TrustMerge_Team_Guide_1.pdf), and [Claude PR reviewer](docs/pr-reviewer.md) |
| `AGENTS.md` | Repository instructions for coding agents, including the required PR review loop |
| `CLAUDE.md`, `GEMINI.md` | Import the shared instructions from `AGENTS.md` for Claude Code and Gemini CLI |

## Architecture

This container view shows the implemented services, their technologies, and their storage dependencies. `just app` starts the two services inside the Docker Compose boundary. Ingestion runs separately.

```mermaid
flowchart TB
    accTitle: TrustMerge container architecture
    accDescr: A reviewer uses the React app served by nginx. nginx proxies API requests to FastAPI, which reads run files and the bundled sample and stores decisions separately. Standalone ingestion normalizes source files and optionally calls Gemini for schema mapping.

    reviewer["Reviewer<br/>React + TypeScript app in browser"]

    subgraph compose["Docker Compose · just app"]
        frontend["Frontend container<br/>nginx · port 80<br/>Static app + API proxy"]
        api["API container<br/>FastAPI · port 9000<br/>Confidence, review, export"]
    end

    files[("Shared filesystem · data/<br/>raw/ · normalized/<br/>runs/ · app_state/")]

    subgraph batch["Standalone batch processing"]
        ingestion["Ingestion container<br/>Python + PyDI<br/>Schema mapping + normalization"]
    end
    gemini["External service<br/>Gemini on Vertex AI"]

    reviewer -->|"HTTP · localhost:3000"| frontend
    frontend -->|"Proxy /api/* · HTTP to api:9000"| api
    api -->|"Read runs / read and append decisions"| files
    ingestion -->|"Read raw inputs / write normalized CSVs"| files
    ingestion -->|"Schema matching when cache is absent"| gemini
```

The [Compose configuration](docker-compose.yml) mounts the repository's `data/` at `/data` in the API container. The API treats run files as read-only and saves decisions separately; this is application behavior, not a read-only Docker mount. It also includes a bundled sample in [containers/api/sample_data/runs/p1_sample/](containers/api/sample_data/runs/p1_sample/). nginx serves the app at `http://localhost:3000` and forwards `/api/` requests to FastAPI. The API is also exposed locally at `http://localhost:9000`.

Ingestion also handles normalization in the same container; there is no separate preprocessing stage. Matching, fusion, and evaluation remain scaffolds and are not started by Compose. The data-flow diagram below shows where the planned stages fit.

## Data flow

Numbered rounded boxes are processes, cylinders are file stores, and rectangles are external inputs or users. Arrows name the data passed between them. Dashed boxes and arrows mark planned stages.

```mermaid
flowchart TB
    accTitle: TrustMerge data flow from source records to reviewed exports
    accDescr: Ingestion writes normalized source CSVs. Planned matching and fusion will produce run files, while the implemented P1 importer and bundled sample already supply the API. The API scores values, presents evidence to a reviewer, saves decisions separately, and exports records with provenance. Planned evaluation adds benchmark scores to the run.

    raw["MaDI-Bench inputs<br/>Forbes · DBpedia · FullContact"]
    ingestion("1. Map and normalize<br/>Ingestion")
    normalized[("D1 · Normalized source tables<br/>data/normalized/*.csv")]
    matching("2. Match entities<br/>Planned")
    fusion("3. Fuse values<br/>Planned")
    runs[("D2 · Run artifacts<br/>data/runs/&lt;run_id&gt;/")]

    p1["Stored P1 output<br/>fused.csv + debug_fusion.jsonl"]
    importer("4. Import stored output<br/>tm-import-pydi")
    evaluation("5. Evaluate fusion<br/>Planned")
    gold["MaDI-Bench gold labels<br/>Validation / test splits"]

    sample[("D3 · Bundled sample<br/>p1_sample · 39 companies")]
    review("6. Score, review and export<br/>FastAPI")
    reviewer["Reviewer<br/>React app"]
    decisions[("D4 · Review decisions<br/>data/app_state/&lt;run_id&gt;/decisions.jsonl")]

    raw -->|"Source CSVs + target schema"| ingestion
    ingestion -->|"Cleaned source records"| normalized
    normalized -.->|"Normalized records"| matching
    matching -.->|"Cluster membership"| fusion
    normalized -.->|"Candidate source values"| fusion
    fusion -.->|"Fused values + candidates + membership"| runs
    p1 -->|"Stored output + optional benchmark scores"| importer
    importer -->|"Run files"| runs
    runs -.->|"Fused values + membership"| evaluation
    gold -.->|"Expected values"| evaluation
    evaluation -.->|"Benchmark scores.json"| runs

    runs -->|"Run files"| review
    sample -->|"Sample run files"| review
    review <-->|"Decisions + history"| decisions
    reviewer -->|"Threshold, decisions, export requests"| review
    review -->|"Queue, evidence, provenance, CSV / JSONL"| reviewer

    classDef planned stroke-dasharray: 5 5
    class matching,fusion,evaluation planned
```

Ingestion reads the cached `data/normalized/schema_mapping.csv`, or generates and saves it through Gemini when absent. The normalized tables are ready for the planned matching and fusion stages. In that planned pipeline, matching produces cluster membership; fusion carries that membership into the run folder alongside fused values and candidates. Today, the app reads the bundled sample or a run created by the P1 importer.

Each run needs `fused.csv`, plus `candidates.csv` for review; `membership.csv`, `scores.json`, and `run.json` are optional. `scores.json` contains benchmark accuracy, not per-value confidence. The API computes confidence from source agreement, or uses matching candidates' model scores when supplied. The full contract and scoring rules are in the [API README](containers/api/README.md).

Review decisions are appended to `decisions.jsonl` and applied when assembling the queue and exports. A decision whose original fused value has changed stays in history but no longer applies. Exports combine run data with applicable decisions without rewriting the run files. CSV upload on the Sources screen only previews columns and suggested mappings; it does not start ingestion or change a run.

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

To refresh the screenshots, follow the [local API instructions](containers/api/README.md#local-api-without-docker), replacing `TM_STATE_DIR=../../data/app_state` in the startup command with `TM_STATE_DIR="$(mktemp -d)"` to use an empty temporary directory. In another terminal, run `just frontend-dev` and open http://localhost:5173. Select `p1_sample` and set the threshold to `0.75`. Capture each screen at a 1440 px viewport width after it loads, without saving review decisions. Keep the images in `docs/screenshots/` in sync with the UI.

## Run the application

Requires Docker with Compose, Bash, and [just](https://just.systems/man/en/packages.html) 1.59.0, matching CI.
Project commands are defined in the root [justfile](justfile). If you already have uv,
install just and list the available recipes with:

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

Open http://localhost:3000 for the app and http://localhost:9000/docs for the API. A 39-entity sample of the MaDI-Bench P1 output ships with the API, so the app works from a clean clone. `just app` starts the API and frontend; ingestion runs separately.

## Run ingestion

From the repo root, with Docker running:

```bash
just ingest    # build the ingestion image, then map, normalize, and write data/normalized
```

`just ingest` runs the one-shot `ingestion` Compose service. It is in the `pipeline` profile, so `just app` does not start it. The service mounts `data/` at `/data` and `data/raw` read-only, runs `cli.py`, and exits nonzero when a step fails. The container runs as uid 1000, like the course containers. Docker Desktop on macOS and Windows handles file ownership itself; on a Linux host, `data/normalized/` must be writable by uid 1000, which it is when your own uid is 1000 (check with `id -u`).

The default input is the Companies `base` dataset. Results appear in `data/normalized/`: 10,085 DBpedia, 2,000 Forbes, and 1,931 FullContact records, plus `sources.json` and `manifest.json` (see [Data versioning](#data-versioning)). The saved `schema_mapping.csv` lets teammates rerun ingestion without Gemini credentials, so the Compose service passes none. An incompatible cached mapping fails validation; rerunning schema matching requires GCP credentials and the ingestion development shell (`containers/ingestion/docker-shell.sh` with `GOOGLE_APPLICATION_CREDENTIALS` set). See the [ingestion README](containers/ingestion/README.md) for setup and normalization details.

Raw MaDI inputs, normalized CSVs, and the mapping are intentionally tracked in Git so a checkout is usable. Regenerate and commit affected CSVs with normalization changes. Other generated artifacts remain ignored. Input provenance and the pinned MaDI revision are recorded in [SOURCE.md](data/raw/madi/SOURCE.md).

## Data versioning

Git versions the inputs and the normalized tables, which are small and needed from a clean clone. DVC is set up for the larger generated pipeline outputs.

| What | Versioned with | Notes |
|---|---|---|
| `data/raw/madi/` | Git | MaDI-Bench inputs copied unchanged from commit `062058d09c8abd97026e6d4e9908b433753f58d3` ([SOURCE.md](data/raw/madi/SOURCE.md)) |
| `data/normalized/*.csv` | Git | The normalized source tables and the cached `schema_mapping.csv`, rewritten by `just ingest` |
| `data/normalized/manifest.json` | Git | Written by ingestion: the container, `code_version` from its `pyproject.toml`, the MaDI-Bench and PyDI commits, whether the schema mapping was `cached` or `generated` (with the Gemini model set in `cli.py`), and the path and sha256 of every file ingestion read and wrote |
| `data/normalized/sources.json` | Git | Per-source `date_published`, `coverage_start`, and `coverage_end`, in the format fusion reads ([team guide](docs/TrustMerge_Team_Guide_1.pdf), section 5.2) |
| Generated pipeline outputs, such as `data/fusion/` and `data/runs/` | DVC, once tracked | `dvc add data/fusion` writes the pointer `data/fusion.dvc`, which is committed to Git |

`manifest.json` and `sources.json` have no timestamps and sorted keys, so rerunning `just ingest` on the same inputs writes byte-identical files and `git diff data/normalized` shows only real changes. `just ingestion-test` fails when the committed manifest no longer matches the committed files. Commit `data/normalized` after `just ingest`.

`sources.json` comes from each source's `<source>_metadata.json` (schema.org `datePublished` and `temporalCoverage`). All three Companies sources have both fields. `trust` is always `null`: it is an optional user preference that the metadata does not hold. A missing metadata file or field is written as `null`, not guessed. `date_published` is the benchmark's release date (2016-06-09 for all three), not the date of the values; fusion (PR #8) uses `coverage_end` as each source's date.

DVC pointers are top-level only: Git keeps `data/<name>.dvc` visible (for example `data/fusion.dvc` or `data/runs.dvc`), but not pointers inside a folder such as `data/runs/<run_id>.dvc`. Track a whole output folder; DVC's cache stores each unchanged file once. The default remote `storage` is committed in `.dvc/config`: `gs://trustmerge-dvc/dvc`, a private bucket in GCP project `trustmerge` (`us-central1`). Pushing and pulling need the team service-account key for `trustmerge-service-account@trustmerge.iam.gserviceaccount.com`; ask a teammate for it. In a new checkout:

```bash
just dvc-setup                          # install DVC 3.67.1; the remote is already configured
dvc remote modify --local storage credentialpath /path/to/key.json
dvc add data/fusion && git add data/fusion.dvc
just data-push                          # upload DVC-tracked data to the remote
just data-pull                          # download it in another checkout
just data-status                        # local changes, then what differs from the remote
```

`--local` writes the key's path to `.dvc/config.local`, which Git ignores; keep the key itself outside the repo and never commit it. Exporting `GOOGLE_APPLICATION_CREDENTIALS` with the key's path also works. `just dvc-setup` installs `dvc` as a uv tool, like `just`; if it is not on your PATH, run `"$(uv tool dir --bin)/dvc"` instead. Without a default remote, `just data-push`, `data-pull`, and `data-status` stop with a message saying how to set one. DVC is not part of `just setup` or CI.

| Container | Reads | Version recorded in |
|---|---|---|
| ingestion | `data/raw/madi/use cases/companies/base/input/` and the cached `data/normalized/schema_mapping.csv` | `data/raw/madi/SOURCE.md` and `data/normalized/manifest.json` |
| matching | `data/normalized/*.csv` (planned) | Planned |
| fusion | `data/normalized/*.csv`, `sources.json`, and matching output | [PR #8](https://github.com/Niloofark/ac215-trust-the-merge/pull/8): a `manifest.json` in each run folder (team guide, section 5.6) |
| evaluation | Fusion runs and MaDI-Bench gold labels (planned) | Planned |
| api | Stored fusion runs and its own reviewer decisions under `data/`, plus a bundled P1 sample run committed with its code; the [API README](containers/api/README.md) has the layout | Not recorded by the API itself: it serves whichever run folders exist, which are generated and so go to DVC once tracked. Its code, the sample, and its dependencies are fixed by the Git commit and `containers/api/uv.lock` |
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

## Development and checks

Local Python development uses Python 3.12 and uv. Frontend development uses Node 22 and npm. Run these commands from the repo root:

```bash
just setup          # install the ingestion, API, and frontend dependencies
just check          # run the same checks as CI
just hooks-install  # optionally enable the repository's Git hooks in this checkout
```

The root `justfile` defines the checks shared by GitHub Actions and the hooks:

| Command | Purpose |
|---|---|
| `just ingestion-test` | Offline ingestion tests, including `& Co.` name handling and cached mapping validation |
| `just api-test` | API tests with coverage |
| `just api-lint` / `just api-format-check` | API Ruff lint and formatting checks |
| `just api-shell` | Open the API container's development shell; run `uvicorn_server` inside for hot reload |
| `just frontend-dev` | Install frontend dependencies and start Vite on :5173; requires the API on :9000 |
| `just frontend-test` / `just frontend-build` | Frontend tests, TypeScript checks, and production build |
| `just frontend-contract-check` | Check that generated frontend API types match the OpenAPI snapshot |
| `just openapi` | Refresh the OpenAPI snapshot and frontend types after API contract changes; requires frontend dependencies |
| `just dvc-install` | Install the pinned DVC release as a uv tool |
| `just dvc-setup [remote]` | Install DVC, run `dvc init` if needed, and optionally set the default remote |
| `just data-push` / `just data-pull` / `just data-status` | Upload, download, or compare DVC-tracked data with the default remote; fail with a hint when none is set |
| `just ingest` | Build the ingestion image and rewrite `data/normalized` through the Compose `ingestion` service |
| `just` or `just --list` | List available recipes |

For local API startup, follow the [API README](containers/api/README.md).

The optional hooks give local feedback using these recipes. Pre-commit checks staged changes for whitespace errors and conflict markers, then runs API Ruff checks when API files are staged. Ruff checks the working tree; it does not stage or fix files. Pre-push runs the full `just check` suite against the current working tree, including uncommitted edits, rather than isolating the commits being pushed. Install all dependencies with `just setup` first. CI validates the committed code, including the API contract; Claude PR review stays in GitHub Actions.

`just hooks-install` sets the repository's local `core.hooksPath` to `.githooks` and refuses to replace a different hooks path or existing custom hooks. To disable these hooks, run `git config --local --unset core.hooksPath`.
Hooks require `just` on the PATH used by Git, including when Git runs through an IDE or GUI client.

For new or changed Python functions, prefer type hints on parameters and return values, especially shared data structures. Keep DataFrame column and missing-value validation explicit. Python static type checking is not yet part of CI.

Claude reviews non-draft PRs for correctness, security, performance, Python type hints, and test integrity. Missing or imprecise type hints are advisory; demonstrated correctness or contract bugs can be blocking. Its performance pass is a static review, with findings tied to workload and evidence. The [reviewer guide](docs/pr-reviewer.md) explains the checks and how to request another review; a human review is still required before merging.

Authoring agents must follow the [PR review loop in AGENTS.md](AGENTS.md#pull-request-review-loop). The [reviewer guide](docs/pr-reviewer.md#review-until-convergence) explains completion criteria and pending cases.
