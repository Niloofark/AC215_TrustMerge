# TrustMerge: Knowing When to Trust the Merge

AC215 Fall 2026 project by Niloofar Karimi, Lily Nguyen, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree. TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence. Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values and their sources. The goal is to raise the share of values accepted automatically while keeping the error rate of accepted values below a chosen tolerance.

Ingestion, the API, and the review app are implemented. Matching, fusion, evaluation, and a separate preprocessing container are scaffolds. The app currently reads stored fusion runs and uses source agreement for confidence; see the [API README](containers/api/README.md) for the scoring rules.

## Application screenshots

These screens use the bundled 39-company P1 sample with an auto-accept threshold of 0.75.

### Inspect sources (step 1: Upload sources)

Inspect loaded sources and reference column mappings, preview additional CSV files, and open the selected run for review. CSV uploads provide a preview; they do not change the loaded run.

![Sources screen showing loaded CSV sources, reference column mappings, and target schema coverage](docs/screenshots/sources.png)

### Review uncertain cases

Compare candidate values, source evidence, and confidence before accepting a value, editing it, or marking it unresolved.

![Review screen showing status counts, the review queue, and candidate values for an uncertain company match](docs/screenshots/review.png)

### Export consolidated data

Inspect consolidated records and per-value provenance, then download the CSV and reviewer decision log. The records table scrolls within the page, so the screenshot shows only part of the 39-row result.

City strings such as `New JerseyTrenton, New Jersey` appear verbatim in the [bundled P1 fusion output](containers/api/sample_data/runs/p1_sample/fused.csv). The screenshots preserve these sample-data artifacts so readers can see the values that need inspection.

![Export screen showing consolidated records, status highlights, selected-value provenance, and download actions](docs/screenshots/export.png)

To refresh these screenshots, run `just app`, choose the bundled P1 sample with no saved review decisions, set the threshold to 0.75, and capture each step at a 1440 px viewport width. Keep the images in `docs/screenshots/` in sync with the UI.

## Repository layout

| Path | Content |
|---|---|
| `justfile` | Project commands for running the app, tests, API generation, and P1 imports (`just --list`) |
| `containers/ingestion` | Schema matching, PyDI normalization, and one cleaned CSV per source ([README](containers/ingestion/README.md)) |
| `containers/preprocessing`, `containers/matching`, `containers/fusion`, `containers/evaluation` | Scaffolds for the remaining pipeline stages |
| `containers/api` | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | React review app ([README](containers/frontend/README.md)) |
| `data/raw/madi/` | Committed MaDI-Bench inputs at the team-pinned revision ([provenance](data/raw/madi/SOURCE.md)) |
| `data/normalized/` | Committed source CSVs and the cached schema mapping |
| `data/runs/<run_id>/` | Local fusion runs read by the API; ignored by Git |
| `docs/` | [Project plan](docs/plan.md), [team guide (PDF)](docs/TrustMerge_Team_Guide_1.pdf), and [Claude PR reviewer](docs/pr-reviewer.md) |

## Data flow

The end-to-end flow is shown below. Dashed nodes mark planned stages.

```mermaid
flowchart TD
    raw["Raw MaDI inputs"] --> ingestion["Ingestion and normalization"]
    ingestion --> normalized["Normalized CSVs"]
    normalized --> matching["Matching (planned)"]
    matching --> fusion["Fusion (planned)"]
    fusion --> runs[("Run folder")]

    p1["Stored P1 output"] --> importer["P1 importer"]
    importer --> runs

    runs --> api["API"]
    api --> frontend["Review app"]
    runs --> evaluation["Evaluation (planned)"]
    evaluation --> scores["scores.json in run folder"]
    scores --> api

    classDef planned stroke-dasharray: 5 5
    class matching,fusion,evaluation planned
```

Ingestion currently produces the normalized CSVs. The app can use its bundled sample or imported P1 output while the remaining stages are built. Each run needs `fused.csv`, plus `candidates.csv` for review; `membership.csv`, `scores.json`, and `run.json` are optional. Evaluation scores belong in `scores.json` in the run folder. The full format is in the [API README](containers/api/README.md).

## Run the application

Requires Docker with Compose, Bash, and [just](https://just.systems/man/en/packages.html).
Project commands are defined in the root [justfile](justfile). If you already have uv,
install just and list the available recipes with:

```bash
uv tool install rust-just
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
cd containers/ingestion
bash docker-shell.sh       # build the image and open its shell
python cli.py              # inside the container: map, normalize, and write CSVs
exit                      # return to the host shell
cd ../..
```

The default input is the Companies `base` dataset. Results appear in `data/normalized/`: 10,085 DBpedia, 2,000 Forbes, and 1,931 FullContact records. The saved `schema_mapping.csv` lets teammates rerun ingestion without Gemini credentials. An incompatible cached mapping fails validation; rerunning schema matching requires GCP credentials. See the [ingestion README](containers/ingestion/README.md) for setup and normalization details.

Raw MaDI inputs, normalized CSVs, and the mapping are intentionally tracked in Git so a checkout is usable. Regenerate and commit affected CSVs with normalization changes. Other generated artifacts remain ignored; DVC setup is still planned. Input provenance and the pinned MaDI revision are recorded in [SOURCE.md](data/raw/madi/SOURCE.md).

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

| Command | Purpose |
|---|---|
| `just ingestion-test` | Offline ingestion tests, including `& Co.` name handling and cached mapping validation |
| `just api-test` | API tests with coverage |
| `just api-shell` | Open the API container's development shell; run `uvicorn_server` inside for hot reload |
| `just frontend-dev` | Install frontend dependencies and start Vite on :5173; requires the API on :9000 |
| `cd containers/frontend && npm ci && npm test && npm run build` | Frontend tests, TypeScript checks, and production build |
| `just openapi` | Refresh the OpenAPI snapshot and frontend types after API contract changes; requires frontend dependencies |
| `just` or `just --list` | List available recipes |

For local API startup, follow the [API README](containers/api/README.md). CI runs ingestion tests, API tests and Ruff checks, frontend tests and builds, and API contract checks.

For new or changed Python functions, prefer type hints on parameters and return values, especially shared data structures. Keep DataFrame column and missing-value validation explicit. Python static type checking is not yet part of CI.

Claude reviews non-draft PRs for correctness, security, performance, Python type hints, and test integrity. Missing or imprecise type hints are advisory; demonstrated correctness or contract bugs can be blocking. Its performance pass is a static review, with findings tied to workload and evidence. The [reviewer guide](docs/pr-reviewer.md) explains the checks and how to request another review; a human review is still required before merging.
