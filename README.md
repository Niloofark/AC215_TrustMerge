# TrustMerge: Knowing When to Trust the Merge

AC215 Fall 2026 project by Niloofar Karimi, Lily Nguyen, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree. TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence. Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values and their sources. The goal is to raise the share of values accepted automatically while keeping the error rate of accepted values below a chosen tolerance.

Ingestion, the API, and the review app are implemented. Matching, fusion, evaluation, and a separate preprocessing container are scaffolds. The app currently reads stored fusion runs and uses source agreement for confidence; see the [API README](containers/api/README.md) for the scoring rules.

## Repository layout

| Path | Content |
|---|---|
| `containers/ingestion` | Schema matching, PyDI normalization, and one cleaned CSV per source ([README](containers/ingestion/README.md)) |
| `containers/preprocessing`, `containers/matching`, `containers/fusion`, `containers/evaluation` | Scaffolds for the remaining pipeline stages |
| `containers/api` | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | React review app ([README](containers/frontend/README.md)) |
| `data/raw/madi/` | Committed MaDI-Bench inputs at the team-pinned revision ([provenance](data/raw/madi/SOURCE.md)) |
| `data/normalized/` | Committed source CSVs and the cached schema mapping |
| `data/runs/<run_id>/` | Local fusion runs read by the API; ignored by Git |
| `docs/` | [Project plan](docs/plan.md), [team guide (PDF)](docs/TrustMerge_Team_Guide_1.pdf), and [Claude PR reviewer](docs/pr-reviewer.md) |
| `AGENTS.md` | Repository instructions for coding agents, including the required PR review loop |
| `CLAUDE.md`, `GEMINI.md` | Import the shared instructions from `AGENTS.md` for Claude Code and Gemini CLI |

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

Requires Docker with Compose. Install [just](https://just.systems/man/en/packages.html) for the shared commands; CI uses version 1.59.0.

    just app            # builds and starts the API on :9000 and the review app on :3000
    just app-logs       # follow logs
    just app-down       # stop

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

This writes `data/runs/p1_stored/`, which the app can load. The import requires Docker Compose.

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
| `just frontend-test` / `just frontend-build` | Frontend tests, TypeScript checks, and production build |
| `just frontend-contract-check` | Check that generated frontend API types match the OpenAPI snapshot |
| `just openapi` | Refresh the OpenAPI snapshot and frontend types after API contract changes; requires frontend dependencies |
| `just --list` | List available recipes |
| `just frontend-dev` | Install frontend dependencies and start Vite on :5173; requires the API on :9000 |

For local API startup, follow the [API README](containers/api/README.md).

The optional hooks give local feedback using these recipes. Pre-commit checks staged changes for whitespace errors and conflict markers, then runs API Ruff checks when API files are staged. Ruff checks the working tree; it does not stage or fix files. Pre-push runs the full `just check` suite, so install all dependencies with `just setup` first. CI validates the committed code, including the API contract; Claude PR review stays in GitHub Actions.

`just hooks-install` sets the checkout's local `core.hooksPath` to `.githooks` and refuses to replace a different hooks path or existing custom hooks. To disable these hooks, run `git config --local --unset core.hooksPath`.

For new or changed Python functions, prefer type hints on parameters and return values, especially shared data structures. Keep DataFrame column and missing-value validation explicit. Python static type checking is not yet part of CI.

Claude reviews non-draft PRs for correctness, security, performance, Python type hints, and test integrity. Missing or imprecise type hints are advisory; demonstrated correctness or contract bugs can be blocking. Its performance pass is a static review, with findings tied to workload and evidence. The [reviewer guide](docs/pr-reviewer.md) explains the checks and how to request another review; a human review is still required before merging.

Authoring agents must follow the [PR review loop in AGENTS.md](AGENTS.md#pull-request-review-loop). The [reviewer guide](docs/pr-reviewer.md#review-until-convergence) explains completion criteria and pending cases.
