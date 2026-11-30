# Testing

How TrustMerge is tested, what each part's tests cover, how CI reports the results, and how to run every check
yourself. Every check runs inside a Docker container, so Docker (with Compose 2.20.0 or newer) is all you need.

## Strategy

The tests form a pyramid: many fast unit tests, fewer integration tests that run a whole command or the API on
small fixed data, and a few system tests that call the running application over HTTP and drive it in a real
browser.

| Level | What it exercises | Where |
|---|---|---|
| Unit | One function or component on hand-made inputs: name cleaning, fusion rules, agreement and confidence, the review queue, URL and threshold helpers, React components with a mocked API | `containers/*/tests/`, `containers/ingestion/test_*.py`, `containers/frontend/src/**/*.test.ts(x)` |
| Integration | A part end to end on small fixtures: each CLI writes its output files and they match the shared formats ([docs/shared_formats](shared_formats/)); the FastAPI app answers through its HTTP routes (`TestClient`) on the bundled sample run; pipelines compile to the YAML Agent Platform runs | the same test folders |
| System | The application as Compose runs it: nginx serving the built frontend in front of the API container. At the API level, pytest calls the running API over HTTP, the pattern of the course's CI tutorial (Lecture 21, `dlops-io/cheese-app-ci-cd`, `tests/system`); Playwright extends it to the reviewer's main flow in Chromium | `containers/api/tests/system/` (pytest), `containers/frontend/e2e/` (Playwright) |

Every part is also linted, and the Python parts measure line coverage, with a floor of 50%. Tests use no network
and no cloud account: Gemini, Vertex AI, Secret Manager and W&B calls are replaced by fakes, and the data is either
made up in the test or committed to the repo (the MaDI-Bench schema, gold and the 39-company `p1_sample` run).

## Tools

| Tool | Used for |
|---|---|
| [pytest](https://docs.pytest.org/) | Python unit and integration tests in every Python part |
| [pytest-cov](https://pytest-cov.readthedocs.io/) | Line coverage of the Python parts; `--cov-fail-under=50` fails the check below 50% |
| [Ruff](https://docs.astral.sh/ruff/) | Python lint (`ruff check`: pycodestyle, Pyflakes, isort, bugbear, pyupgrade, Ruff's own rules) and formatting (`ruff format --check`), same settings in every part |
| [Vitest](https://vitest.dev/) | Frontend unit and component tests, with the API mocked |
| `tsc` | Frontend type check, run by `npm run build` |
| [ESLint](https://eslint.org/) | Frontend lint: JavaScript and typescript-eslint recommended rules and the React hooks rules (`containers/frontend/eslint.config.js`); warnings fail it |
| [httpx](https://www.python-httpx.org/) | The API's system tests call the running API with it |
| [Playwright](https://playwright.dev/) | System tests in Chromium, run in Playwright's own Docker image |
| Docker Compose | Starts the app for the system test (`scripts/app.sh up`) and checks that `docker-compose.yml` parses |
| `uv lock --check`, `nginx -t` | The Python lock files match `pyproject.toml`; nginx accepts the review app's rendered configuration |

## What each part's tests cover

Counts and coverage as measured on this branch with `scripts/check.sh` (line coverage of the part's own code, tests
excluded).

| Part | Tests | Coverage | What they cover |
|---|---:|---:|---|
| ingestion | 57 | 85.5% | Name and country normalization (`& Co.`, list values), the cached schema mapping and its validation, `sources.json` and `manifest.json` (versioning), the CLI on small sources |
| matching | 119 | 94.0% | Attribute types and the cleaned columns Splink compares, loading sources, each pair's training (refusals, untrained levels), the borrowed-model fallback for small sources, one-to-one links, clustering that never puts two records of one source together, output files and stale-input checks, saved models (reuse, retraining, damaged files, W&B logging) and training pairs in parallel |
| fusion | 121 (+2 skipped) | 66.7% | Rule baselines and the tuned rules, value agreement, candidates and clusters, features and the calibrated confidence model, error reports, industry mapping, the prediction service (`fusion-serve`), W&B tracking with fakes, shared output formats. The 2 skipped tests need a full MaDI-Bench clone: they check the vendored scorer is byte-identical and scores like the original |
| evaluation | 24 (+1 skipped) | 62.4% | Grading fusion runs and matching output against the committed gold, refusing a run fused on another split, the CLI. The skipped test needs a full MaDI-Bench clone |
| ml-workflow | 24 | 77.4% | The Kubeflow pipelines compile to the shape Agent Platform runs, upload-run IDs and inputs, the training job definition, the local rerun commands |
| api | 256 | 98.8% | Every route through FastAPI's `TestClient`: runs, summary, review queue, decisions and the append-only review log, CSV export with provenance, the decision log, uploads, the API key, logging and metrics, key-people agreement, the P1 importer; `openapi.json` matches the API |
| frontend | 165 | not measured | API client, routes and thresholds, queue and review helpers, keyboard shortcuts, the cell review card, provenance panel, review and export pages, the source catalog, the nginx configuration template |
| e2e (system), API | 5 | n/a | Over HTTP to the API container: health, the sample run is listed, the review queue is least confident first, a decision is saved, counted, logged and exported, invalid requests are refused (skipped in `scripts/check.sh api`) |
| e2e (system), browser | 3 | n/a | `/api/health` answers through the app's `/api/` path; accepting a value on `p1_sample` saves it, the reviewed count goes up by one and the next value opens; the export page downloads the CSV with provenance, which includes the accepted value |

Fusion and evaluation coverage includes the vendored MaDI-Bench scorer (`_madi/`), which is only partly exercised
here. The vendored files are excluded from Ruff, because they must stay byte-identical to the pinned clone.

## Checks for the job worker (in progress)

MS4 part F adds a worker (the process that runs a queued job) and two checks for it. They are not in the repository yet.
This section says what they will do. If a part does not land, the README names it as cut.

| Check | What it will do |
|---|---|
| `scripts/check.sh worker` | The worker's `uv.lock` check, Ruff, and pytest with line coverage that fails under 50% (`--cov=tm_worker`). Its tests start their own `redis-server` on a free port in a temporary folder, and replace the ingestion, matching and fusion commands with small fake scripts. They need no network and no other stack's Redis |
| `scripts/check.sh worker-image` | Builds the worker's runtime image, runs each stage command with `--help`, then runs `tm-worker smoke`: ingestion, matching and fusion on a small committed fixture plus a 30-row upload, and checks that `fused.csv` exists. It proves that the three stages run in one image |

```bash
scripts/check.sh worker           # in progress (part F)
scripts/check.sh worker-image     # in progress (part F)
```

The worker's tests will cover: the settings and their limits, the job and chunk formats against their JSON Schemas,
building the mapping with no Gemini call, splitting an upload into chunks, a job's stages in order, two chunks
finishing together queueing the merge step once, a failed chunk failing the job, a stage that outlives its timeout
being killed, a half-written run refusing to publish, a lost worker being marked failed, and the job records
surviving a Redis restart. System tests of the whole job flow in Compose (part J) and a Jev pass against a fake
service (part JJ) are also in progress. Neither is described further here until it merges.

## How CI reports results

The [Tests workflow](../.github/workflows/tests.yml) runs on every pull request and on every push to `main`. It has one
job per part, each running `scripts/check.sh <part>`, plus the system test job **System test (Compose + Playwright)**.
A failing lint, test, coverage floor or build fails its job, and so the PR's checks.

- **Job summary.** After the check, every job adds a short section to the run's summary page (Actions → the run →
  Summary): tests passed, failed and skipped, and for the Python parts the line coverage. It runs even when the
  check failed, so a failure still shows how many tests failed.
- **Artifacts.** Each job uploads its reports as `test-reports-<part>`: `report.xml` (JUnit) and, for Python parts,
  `coverage.xml` (Cobertura). The system test uploads `system-report.xml` (API) and `e2e-report.xml` (browser), and on failure `playwright-report`, the HTML
  report with each failed test's trace, screenshot and network calls (open it with `npx playwright show-report`).
- **Logs.** The coverage table with missing lines (`--cov-report=term-missing`) is in each Python job's log. When the
  system test fails, the API and frontend container logs are printed too.

The [Dev shells workflow](../.github/workflows/dev-shells.yml) runs the same `scripts/check.sh` parts on ARM runners
when the container setup changes, and builds every Compose image.

## Run the checks yourself

From the repo root (any folder works; the scripts find the repo):

```bash
scripts/check.sh                       # every part except e2e, stopping at the first failure
scripts/check.sh api frontend          # only these parts
scripts/check.sh e2e                   # the system test (a few minutes; see below)
```

Each Python part writes `report.xml` and `coverage.xml` to `containers/<part>/`, the frontend writes
`containers/frontend/report.xml` (all git-ignored).

### Inside a part's development shell

To iterate on one part, open its shell (`containers/<part>/docker-shell.sh`) and run the steps one by one:

```bash
# Python parts (ingestion, matching, fusion, evaluation, ml-workflow, api)
uv lock --check
ruff check .                 # ruff check --fix . fixes what it can
ruff format --check .        # ruff format . rewrites the files
pytest -q --cov=. --cov-report=term-missing      # --cov=fusion_engine / trustmerge_eval / trustmerge_api in those parts
pytest -q tests/test_run.py -k borrowed          # one file or one test

# frontend
npm run lint
npm test                     # npx vitest src/utils for one folder, npx vitest --watch while editing
npm run build                # type check and production build
```

A one-off command works without opening the shell, e.g. `containers/fusion/docker-shell.sh pytest -q`.

### The system test

`scripts/check.sh e2e`:

1. starts the app with `scripts/app.sh up` (the API on :9000, the review app on :3000), adding
   `containers/frontend/e2e/compose.e2e.yml`, which gives the API an empty in-memory review log, so every run starts
   with an empty review log at app start (the API system tests add one decision before Playwright runs) and
   `data/reviews` is never touched;
2. waits until `http://localhost:3000/api/health` answers;
3. runs the API's system tests (`pytest tests/system` in the API's dev shell, with `TM_SYSTEM_API_URL` set to the
   running API, so they fail rather than skip when it does not answer);
4. runs `npx playwright test` in the `mcr.microsoft.com/playwright` image of the version `package.json` pins, on the
   app's Compose network (base URL `http://frontend`);
5. stops the app with `scripts/app.sh down`, whether or not the tests passed.

It is not part of the default `scripts/check.sh` run, because it builds and starts the app (a few minutes the first
time). It uses the same containers as `scripts/app.sh up`, so it stops an app you already had running. Reports land in
`containers/api/system-report.xml`, `containers/frontend/test-results/` and `containers/frontend/playwright-report/`.
The API's system tests also run against an API you started yourself, e.g.
`containers/api/docker-shell.sh bash -c "TM_SYSTEM_API_URL=http://trustmerge-api:9000 pytest tests/system"` after
`docker network connect trustmerge-dev trustmerge-api`. Against your own app this appends a real decision: an
`edit` to `System Test Co` by reviewer `system-test` in `data/reviews/p1_sample.jsonl`. It edits the first cell in
the review queue that nobody has reviewed yet (the least confident one). The log is append-only, so to override the
value, record a later decision for that cell in the review app (accept or mark unresolved; the latest one counts).
The cell then still counts as reviewed. To remove the decision completely, stop the app and delete the lines with
`"reviewer": "system-test"` from that file.

To run the Playwright tests against an app you started yourself, e.g. while writing a test, from
`containers/frontend` on a computer with Node 22 (the review decisions then go to `data/reviews`):

```bash
npm ci && npx playwright install chromium
npx playwright test                    # PLAYWRIGHT_BASE_URL=http://localhost:5173 for the Vite dev server
npx playwright test --ui               # step through the tests in Playwright's UI
```

## Manual test script

A click-through for a demo or after a change Playwright does not cover. Start the app with an empty review log:

```bash
COMPOSE_FILE=docker-compose.yml:containers/frontend/e2e/compose.e2e.yml scripts/app.sh up
```

| # | Step | Expected result |
|---|---|---|
| 1 | Open <http://localhost:3000/api/health> | JSON with `"status": "ok"` and `runs` of at least 1 |
| 2 | Open <http://localhost:3000> | The sources page: the newest run is selected and its sources are listed |
| 3 | Open <http://localhost:3000/runs/p1_sample/review> | The review queue on the left, the first value on the right with its candidates; the header says how many values are left and `0 reviewed so far` |
| 4 | Type a name in **Reviewer**, then press **Accept** | The header now says `1 reviewed so far`, one fewer value is left, and the next value opens |
| 5 | Select another value, press **Edit**, type a correction, **Save edit** | Saved; `2 reviewed so far` |
| 6 | Select another value, press **Mark unresolved** | Saved; `3 reviewed so far` |
| 7 | Reload the page | The three decisions are still there (the counts are unchanged) |
| 8 | Move the threshold slider | The counts of auto-accepted and to-review values change; the URL gets `?threshold=` |
| 9 | Open <http://localhost:3000/runs/p1_sample/export>, press **Download CSV with provenance** | A CSV downloads with `entity_key, cluster_id, member_records` and four columns per attribute (value, `_status`, `_confidence`, `_sources`); the three values show `reviewer_accepted`, `reviewer_edited`, `reviewer_unresolved` |
| 10 | Press **Download decision log** | A JSON-lines file with one line per decision, with the reviewer's name |
| 11 | Open <http://localhost:9000/docs> | The API's interactive documentation |

Stop the app afterwards with `scripts/app.sh down`; the in-memory review log is discarded with it.
