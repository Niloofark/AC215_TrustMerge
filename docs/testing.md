# Testing

How TrustMerge is tested, what each part's tests cover, how CI reports the results, and how to run every check
yourself. Every check runs inside a Docker container, so Docker (with Compose 2.20.0 or newer) is all you need.

## Strategy

Each Python application keeps its tests beside its own dependencies in `containers/<part>/tests/`.

| Level | What it exercises | Example |
|---|---|---|
| Unit | One function or component with fixed inputs or fakes | `containers/ingestion/tests/unit/test_utils.py` checks company-name cleanup. React unit tests stay next to the components in `containers/frontend/src/`. |
| Integration | Code working across a boundary, such as FastAPI routing, a CLI writing files, or a worker using Redis | `containers/api/tests/integration/test_api.py` calls the routes with FastAPI's `TestClient`. |
| System | The running Compose application, including nginx, the API, Redis and workers | `containers/api/tests/system/test_system_api.py` sends real HTTP requests. `containers/frontend/e2e/` drives the same stack in Chromium. |

Each Python check reports line coverage. The full unit and integration run must reach 70% for each part (MS5; it was 50% for MS4). A unit-only report shows how much the fast suite exercised. Tests use fixed data and local substitutes for paid cloud services. The optional cloud integration tests need local Firestore and Storage emulators. Three benchmark comparisons need a full MaDI-Bench clone.

## Tools

| Tool | Used for |
|---|---|
| [pytest](https://docs.pytest.org/) | Python unit and integration tests in every Python part |
| [pytest-cov](https://pytest-cov.readthedocs.io/) | Line coverage of the Python parts; `--cov-fail-under=70` (`COVERAGE_FLOOR` in `scripts/check.sh`) fails the check below 70% |
| [Ruff](https://docs.astral.sh/ruff/) | Python lint (`ruff check`: pycodestyle, Pyflakes, isort, bugbear, pyupgrade, Ruff's own rules) and formatting (`ruff format --check`), same settings in every part |
| [Vitest](https://vitest.dev/) | Frontend unit and component tests, with the API mocked |
| `tsc` | Frontend type check, run by `npm run build` |
| [ESLint](https://eslint.org/) | Frontend lint: JavaScript and typescript-eslint recommended rules and the React hooks rules (`containers/frontend/eslint.config.js`); warnings fail it |
| [httpx](https://www.python-httpx.org/) | The API's system tests call the running API with it |
| [Playwright](https://playwright.dev/) | System tests in Chromium, run in Playwright's own Docker image |
| Docker Compose | Starts the app for the system test (`scripts/app.sh up`) and checks that `docker-compose.yml` parses |
| `uv lock --check`, `nginx -t` | The Python lock files match `pyproject.toml`; nginx accepts the review app's rendered configuration |

## What each part's tests cover

The table below is a **13 December baseline**, measured with `scripts/check.sh --suite full <part>` on `935b520` plus
the MS5 coverage and retraining changes. Coverage measures each part's own lines, excluding tests. The floor is 70%.
For the **15 December results** on `770e7b1a`, see the [release coverage table](../README.md#coverage-floor-and-automatic-retraining).
In that [CI run](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49625847835), MCP passed 121 pytest
and 10 Node tests with 95.20% Python coverage, up from the 93% baseline below.

| Part | Tests | Coverage | What they cover |
|---|---:|---:|---|
| ingestion | 57 | 86% | Name and country normalization (`& Co.`, list values), the cached schema mapping and its validation, `sources.json` and `manifest.json` (versioning), the CLI on small sources |
| matching | 186 | 95% | Attribute types and the cleaned columns Splink compares, loading sources, each pair's training (refusals, untrained levels), the borrowed-model fallback for small sources, one-to-one links, clustering that never puts two records of one source together, output files and stale-input checks, saved models (reuse, retraining, damaged files, W&B logging, the W&B key read from Secret Manager, each trained pair logged as an aliased artifact), training pairs in parallel, the `merge` step that combines the matches of several chunks (the same one-to-one and one-record-per-source rules, independent of chunk order), and the Jev matcher on a fake service |
| fusion | 296 (+2 skipped) | 83% | Rule baselines and the tuned rules, value agreement, candidates and clusters (including clusters borrowed from P1 and P4 and the `fusion-clusters` CLI), features and the calibrated confidence model, error reports, industry mapping, the prediction service (`fusion-serve`), W&B tracking with fakes, shared output formats, Jev fusion with its fake client and cost cap; in MS5 also the Jev rules (picking per attribute, the agreement rule), the final test split for Jev, the general-LLM comparison against a fake Claude, and the validation gate (`fusion-gate`). The 2 skipped tests need a full MaDI-Bench clone: they check the vendored scorer is byte-identical and scores like the original |
| evaluation | 118 (+1 skipped) | 72% | Grading fusion runs and matching output against the committed gold, refusing a run fused on another split, the CLI; in MS5 also the vendored scorer's rules for companies (the comparator of each attribute and its edge cases, list and member parsing, which record a company is graded against, refusing a submission it cannot anchor). The skipped test needs a full MaDI-Bench clone |
| ml-workflow | 43 | 88% | The Kubeflow pipelines compile to the shape Agent Platform runs, upload-run IDs and inputs, the training job definition, the local rerun commands; the Gate step after Training (`fusion-gate` against the current model) and Promote after Gate, the one-step `--gate` and `--promote` flags, `training_run.json`; the shell prelude that resolves `current.json` to the current model (the pinned model without one, a stop on a bad pointer); Promote itself: a model becomes current only when `gate.json` says deploy, only `current.json` changes, the pointer records the previous model |
| api | 675 (+2 skipped) | 95% | Every route through FastAPI's `TestClient`: runs, summary, review queue, decisions and the append-only review log, CSV export with provenance, the decision log, uploads, the API key, logging and metrics, key-people agreement, the P1 importer; the job routes (validation and error order, idempotency, the Redis job store against a real `redis-server`, retry, `/api/capabilities`, the shared job formats, app runs listed next to the benchmark runs); `openapi.json` matches the API. |
| worker | 378 (+1 skipped) | 96% | The settings and their limits (including the model `current.json` names on the share, with the pinned one as fallback), the job and chunk formats against their JSON Schemas, the capabilities report, the RQ worker against a real `redis-server`, and the real job steps with fake stage commands: no Gemini call, chunk splitting, stage order, fan-in (two chunks finishing together queue the merge once), failures, timeouts that kill a stage and its children, atomic publish, lost workers marked failed, records surviving a Redis kill, `submit-local` and `tm-worker smoke`. Coverage is `tm_worker` only |
| mcp | 33 pytest + 10 Node | 93% | The MCP server's tools against a fake API (`api_client`, `server`, `models`, `settings`), the stdio flow end to end (`e2e_check.py`), and the widget harness in Node |
| frontend | 280 | not measured | API client, routes and thresholds, queue and review helpers, keyboard shortcuts, the cell review card, provenance panel, review and export pages, the source catalog, the nginx configuration template, and the job screens: the new-job form and its mapping, the job page and its polling, the stage stepper, the error messages, the Recent jobs list |
| e2e (system), API | 14 | n/a | Over HTTP to the API container: health, the sample run is listed, the review queue is least confident first, a decision is saved, counted, logged and exported, invalid requests are refused (5 tests); and the job flow on real jobs (5 tests, plus 4 restart tests that `check.sh` runs in 3 phases). The system runner selects them separately from `scripts/check.sh api`. Job tests skip when jobs are off. [Details](#system-tests-of-the-job-flow) |
| e2e (system), browser | 9 | n/a | `/api/health` answers through the app's `/api/` path; accepting a value on `p1_sample` saves it, the reviewed count goes up by one and the next value opens; the export page downloads the CSV with provenance, which includes the accepted value (3 tests); and the job flow: a CSV and one company turned into runs, a reload during a job, a failed job and Retry, a file over 25 MB, and Jev matching and fusion through the local service (6 tests) |

Fusion and evaluation coverage includes the vendored MaDI-Bench scorer (`_madi/`), which is only partly exercised
here. The vendored files are excluded from Ruff, because they must stay byte-identical to the pinned clone.

## What has no tests

The course asks for a list of the functions and modules that lack tests: functions that no test runs at all, and
parts with no automated tests or no coverage measurement, each with the reason.

| Part | Module | Not tested | Why |
|---|---|---|---|
| fusion, evaluation | `_madi/fusion_rules.py` | The comparators of the other MaDI-Bench domains (music, games, products, papers): `authors_tokenset_equality`, `case_folded_set_equality`, `casefold_match`, `count_drift_match`, `full_date_match`, `gold_elements_present`, `hardware_strict_spec_match`, `punct_collapse_match`, `unicode_fold_tokens`, `usb_if_hardware_strict` | Vendored and byte-identical to the benchmark; TrustMerge grades companies only. Evaluation tests every companies comparator |
| fusion, evaluation | `_madi/fusion_gold.py`, `_madi/fusion_score.py` | Reading gold from the benchmark's source files (`source_record_ids` and helpers), the papers author keys, the products id translation | Vendored; other domains or a full clone only |
| fusion | `inspect_benchmark.py` | The whole module | A one-off script that printed the benchmark's files in MS1 |
| fusion | `error_report.py` | Rebuilding the MaDI pipelines' own outputs (`load_p1`, `load_p3`, `load_p4`, `rebuild_p4_cleaning`, `run`, `cli`) | Needs the full MaDI-Bench clone with the pipelines' outputs; the error categories it uses are tested |
| fusion | `agreement.py` | `bootstrap_by_cluster` | The slow, general bootstrap; the fast `bootstrap_ratio` used in runs is tested |
| fusion | `features.py`, `train.py`, `serve.py`, `gate.py` | The `cli()` and `parse_args()` wrappers | Thin wrappers; the functions they call are tested (`fusion-gate` through `main`) |
| evaluation | `cli.py` | `cli()` | A thin wrapper around `main`, which is tested |
| frontend | all | Line coverage is not measured | Vitest runs 280 unit and component tests and the build type-checks everything, but `npm run test` (`vitest run`) has no coverage reporter and no floor |
| infra | `infra/cloud-run/` (Pulumi, TypeScript) | Deploying for real | Type checks and Pulumi mock tests only (`pulumi.yml`); the release workflow's smoke checks test a real deploy after merge |
| scripts | `deploy.sh`, `pipeline.sh`, `data.sh`, `app.sh` and the other shell scripts | No unit tests | They call Docker, gcloud and DVC on real projects; `check.sh` and the CI workflows run several of them, and `test_cloud_release.sh` covers the release script. `deploy.sh promote` was checked by hand against a fake `gcloud` |
| ml-workflow | `.github/workflows/retrain.yml`, the training pipeline on Agent Platform | A cloud run | A run trains on Vertex AI and costs money. CI compiles the pipeline (Gate after Training, Promote after Gate), tests Promote on folders, and `test_retrain_select.py` checks which pushes retrain; `fusion-gate` itself is tested in fusion |
| ml-workflow | `cli.py` | `submit()` running a real job, `prepare_work_folder` against the bucket, `main()` submitting | They call Agent Platform and Cloud Storage; their arguments and the compiled pipelines are tested |
| notebooks | `fusion_error_analysis.ipynb` | Not run in CI | An analysis notebook; no part imports it |

## Checks for the job worker

MS4 part F adds a worker (the process that runs a queued job) and two checks for it. This section says what they do. In CI, `worker` is the **Worker (pytest)** job, and `worker-image` runs in the system test job on the image that job has just built.

| Check | What it does |
|---|---|
| `scripts/check.sh worker` | The worker's `uv.lock` check, Ruff, and pytest with line coverage that fails under 70% (`--cov=tm_worker`). Its tests start their own `redis-server` on a free port in a temporary folder, and replace the ingestion, matching and fusion commands with small fake scripts. They need no network and no other stack's Redis |
| `scripts/check.sh worker-image` | Builds the worker's runtime image, runs each stage command with `--help`, then runs `tm-worker smoke`: ingestion, matching and fusion on a small committed fixture plus a 30-row upload, and checks that `fused.csv` exists. It proves that the three stages run in one image |

```bash
scripts/check.sh worker
scripts/check.sh worker-image
```

What the worker's tests cover:

- the settings and their limits, and the job and chunk formats against their JSON Schemas;
- the capabilities report the worker writes to Redis: Jev fusion, Jev matching (which also needs a working matcher command), the calibrated model and the chunk size;
- the RQ worker on a real `redis-server`: it listens to `tm-high` before `tm-default`, queues JSON and never a pickle, and registers with a short time to live;
- the real job steps, with fake stage commands: building the mapping with no Gemini call, splitting an upload into chunks,
  a job's stages in order, two chunks finishing together queueing the merge step once, a failed chunk failing the job, a
  stage that outlives its timeout being killed, a half-written run refusing to publish, a lost worker being marked
  failed, and the job records surviving a Redis restart;
- `tm-worker smoke` on fake stage commands: the stage order, no credentials passed to a stage, a failing, missing or hanging stage, and a work folder that is not empty. The whole job flow in Compose is covered by the system tests in
[the next section](#system-tests-of-the-job-flow). The full Compose suite selects Jev for matching and fusion in Chromium. A local HTTP service answers the worker's requests with fixed probabilities and a zero cost. The test checks that both stages sent requests, the run opened for review and zero values were accepted automatically. The quick suite omits this test. A custom `TM_E2E_EXTRA_COMPOSE` uses its own provider settings and skips the built-in Jev test. The dummy key and cache belong to the test stack.

## System tests of the job flow

`scripts/check.sh e2e` runs these in a real Compose project with **two workers**, a chunk size of 200 rows
(`TM_CHUNK_ROWS=200`) and the worker's test hooks on, on a small copy of the benchmark
(`containers/worker/tests/fixtures/baseline_small`, see its README) so that a job takes seconds, not the minutes of the
full benchmark. Nothing is faked: the API, Redis, the RQ workers and the three stage tools (ingestion, matching and
fusion) are the ones the app runs. The two test hooks make a failure and a slow job possible: a job whose source is
named `slow_me` waits 15 s in each chunk, and one named `fail_once` fails in fusion unless the job is a retry.

**With jobs off** (`TM_JOBS_ENABLED=false`, as on Cloud Run) these tests skip themselves, because `/api/capabilities`
says `jobs_enabled: false`. **With jobs on** but the queue or a worker down, they fail.

API system tests (`containers/api/tests/system/test_jobs_system.py`, over HTTP):

| Test | What it checks |
|---|---|
| `test_capabilities_describe_this_stack` | Two workers are registered, the chunk size is 200, the upload limit is 25 MB, Splink matching and tuned fusion are available |
| `test_the_same_idempotency_key_gives_one_job` | The same `Idempotency-Key` and request twice: 201, then 200 with the same job, and one job in the list. The key with a different request is 409 `idempotency_conflict`. The job succeeds |
| `test_a_file_over_25_mb_is_refused` | A file of 25 MB + 1 KB is 413 `file_too_large`, and no job is made |
| `test_two_jobs_at_once_get_their_own_runs` | Two jobs started together finish with different run IDs, and each run holds its own source and not the other's |
| `test_a_three_chunk_job_succeeds` | 450 rows run as 3 chunks: `chunks.total` is 3, all three succeed, the job succeeds, the run lists the source with 450 records |
| `test_restart_phase1_a_job_finishes`, `..._phase2_...`, `..._phase3_...` | The restart test, below |

After the Playwright tests, `check.sh` also checks that the 3-chunk job left a non-empty `matching/merge.json` in its job
folder (`docker compose exec api`, which shares `/e2e` with the workers). Only a job of several chunks runs matching's
`merge` step, so the file proves the merge ran. The merge result is the matching step's own:
[its tests](../containers/matching/README.md).

**The restart test** has four tests in three phases. `check.sh` runs each phase as its own pytest call (`TM_RESTART_PHASE`
and `-k restart_phaseN`, so an ordinary run skips them) and restarts part of the stack between them:

1. *Phase 1.* A job finishes.
2. `docker compose restart redis`.
3. *Phase 2.* The finished job is still in `GET /api/jobs` with the same state and run (Redis keeps its data in an
   append-only file), and a new job runs to the end, which shows the workers found Redis again. Then a `slow_me` job is
   started and the test waits until its chunk is running.
4. `docker compose restart --timeout 1 worker`. Compose gives both workers one second to stop before killing
   them while the chunk sleeps.
5. *Phase 3.* The new workers' reconcile loop finds the step has no lease and fails the job with `worker_lost` (the old
   lease expires after at most nine seconds, then two recovery scans run three seconds apart), and **Retry** makes a
   new job that succeeds.

Browser tests (`containers/frontend/e2e/jobs.spec.ts`, Playwright):

| Test | What it checks |
|---|---|
| A CSV upload becomes a run that can be reviewed and exported | Choose a CSV on Sources, press **Run the pipeline with this file**, map the columns, name the source, press **Start the job**, wait for **The run is ready.**, open the run, accept a value, download the CSV with provenance (it has `reviewer_accepted` and the new source). The job is in Recent jobs |
| One company becomes a run, and an edited value is in the decision log | The **One company** form, then the same job screen, then **Edit** a value in the new run. `GET /api/runs/<run>/decisions` holds the edit |
| A page reload during a slow job keeps showing the job | A `slow_me` job; reload the job page while it runs; it still shows the job and goes on to finish |
| A failed job says why in plain words, and Retry succeeds | A `fail_once` job fails while fusing; the page names the stage and says why; **Retry** opens a new job that succeeds |
| A file over 25 MB shows the API's size message | A 25 MB + 1 KB file on Sources shows the API's "file larger than 25 MB" (a 26 MB file would be refused by nginx's own 26 MB limit first, with its own page) |

`review.spec.ts` and `health.spec.ts` still pass on the sample run.

**The fixtures** are in `containers/frontend/e2e/fixtures/`: `upload_30.csv` and `upload_450.csv`, the first 30 and 450
rows of the benchmark's `easy/input/data/forbes.csv` with the columns renamed (`Company ID`, `Company Name`, `Country`,
`Industry`, `Assets (bn USD)`, `Revenue (bn USD)`). `make_uploads.py` in that folder makes them. 450 rows are 3 chunks at
200 rows. The system tests read the same files, from `containers/frontend/e2e/fixtures/`.

## How CI reports results

The [Tests workflow](../.github/workflows/tests.yml) picks checks from the files changed in each PR.
Open a draft PR while you work. Mark it ready when you want the full pre-merge run. Opening or reopening a PR as ready also starts that run.

| Event or change | Checks |
|---|---|
| PR opened, updated or reopened | Lint and unit checks for affected components. Frontend changes also check types, the build, the generated API client and the rendered nginx configuration. |
| PR changes only Cloud Run infrastructure | Pulumi type checks and mock tests. |
| PR changes only docs or screenshots | Workflow selection checks. Changes to shared formats or unknown paths run all fast component checks. |
| PR opened, reopened or marked ready, or a ready PR receives `run pre-merge` | All unit and integration suites, the 70% Python coverage gates, infrastructure checks, worker smoke, the full real HTTP suite and two Chromium smoke tests. |
| Merge or push to `main` | Workflow and infrastructure checks. Release requires approval for the final PR commit and a successful pre-merge run for the merged tree. It promotes the saved images by digest. [Release approval](../infra/cloud-run/release/README.md#approve-a-release) |
| Push to `main` that changes ingestion, matching, fusion or ml-workflow code, or the benchmark inputs | The [Retrain workflow](../.github/workflows/retrain.yml): the four pipeline parts' full suites, then the training pipeline on Agent Platform, ending with the validation gate and Promote ([Automatic retraining](../README.md#automatic-retraining-ms5)). `scripts/test_retrain_select.py` checks which pushes retrain; the Tests workflow runs it on every PR |
| Push to `milestone4` or manual Tests run | All component suites, worker smoke, the full real HTTP suite and all nine Chromium tests. |

One pre-merge Chromium test uploads a CSV, reviews a result and exports it. The other runs a company through Jev matching and fusion with a local test service. Manual and milestone runs also include the other seven Chromium tests. Run the full suite locally with `scripts/check.sh e2e`. To run the same selection as pre-merge, use `TM_E2E_ONLY="--grep @premerge" scripts/check.sh e2e`.

Each component job builds its image once. Lint and tests use that image on the same runner. Deployed components add the test tools to temporary containers. The frontend uses a pinned Debian nginx base so checks and the production build use the same pinned Node binary.

Ordinary PR runs upload test reports. Full runs also save the API, frontend, MCP and worker images after their component checks pass. The system job loads those four images and verifies their Docker IDs. After merge, the release workflow promotes those same images by digest. Pre-merge keeps the four image artifacts for seven days. Manual and milestone runs keep them for one day. The [course CI tutorial](https://github.com/dlops-io/cheese-app-ci-cd/blob/main/README.md#part-5-github-actions-remote-ci) uses the same principle of building and sharing tested images.

The earlier split workflow uploaded 3.6 GB of images in a full run. The four runtime images accounted for 904 MB of that, including the 558 MB worker. The system job now waits for the four deployed components to finish their checks. The other component jobs can run alongside it.

Before merging, wait for **Pre-merge tests** on the current merge candidate. A new commit cancels an older full run and runs fast checks. After pushing to a ready PR, add the `run pre-merge` label. Remove it first if it is already there. Repeat if the base changes. A successful pre-merge run records the merge candidate. Unit checks can finish alongside it. On a plan that supports protecting this private repo, require both **Selected tests** and **Pre-merge tests** on `main`. The [release gate](../infra/cloud-run/release/README.md) checks the merged files against the tree recorded by the pre-merge run.

If the team accepts local evidence during an Actions outage, run the full checks from a checkout that combines
the current PR and base. Post the two commit IDs, test output, and independent review on the PR. Run the checks
again if either commit changes. Use the same component and system commands as CI.

```bash
scripts/check.sh
scripts/check.sh worker-image
scripts/check.sh e2e
```

- **Job summary.** After the check, every job adds a short section to the run's summary page (Actions → the run →
  Summary): tests passed, failed and skipped, and for the Python parts the line coverage. It runs even when the
  check failed, so a failure still shows how many tests failed.
- **Artifacts.** Each job uploads its reports as `test-reports-<part>`: `report.xml` (JUnit) and, for Python parts,
  `coverage.xml` (Cobertura). The full component run measures unit and integration coverage together and includes `htmlcov/index.html`. The system test uploads `system-report.xml` (API) and `e2e-report.xml` (browser), and on failure `playwright-report`, the HTML
  report with each failed test's trace, screenshot and network calls (open it with `npx playwright show-report`).
- **Logs.** The coverage table with missing lines (`--cov-report=term-missing`) is in each Python job's log. When the
  system test fails, the API, frontend, worker and Redis container logs are printed too.

## Run the checks yourself

From the repo root (any folder works; the scripts find the repo):

```bash
scripts/check.sh                       # every part except e2e, stopping at the first failure
scripts/check.sh --suite lint api      # API lint and formatting
scripts/check.sh --suite unit api      # API lint and unit tests
scripts/check.sh --suite integration api # API integration tests
scripts/check.sh api frontend          # full component checks for these parts
scripts/check.sh mcp                   # if the MCP server is in this checkout
scripts/check.sh e2e-quick             # optional local HTTP and browser smoke test
scripts/check.sh e2e                   # the full system test (a few minutes; see below)
```

Each Python part writes `report.xml` and `coverage.xml` to `containers/<part>/`, the frontend writes
`containers/frontend/report.xml` (all git-ignored).

### Inside a part's development shell

To iterate on one part, open its shell (`containers/<part>/docker-shell.sh`) and run the steps one by one:

```bash
# Python parts (ingestion, matching, fusion, evaluation, ml-workflow, api, worker)
uv lock --check
ruff check .                 # ruff check --fix . fixes what it can
ruff format --check .        # ruff format . rewrites the files
pytest -q --cov=. --cov-report=term-missing      # --cov=fusion_engine / trustmerge_eval / trustmerge_api / tm_worker in those parts
pytest -q tests/unit                             # fast tests in this part
pytest -q tests/integration                      # integration tests in this part
pytest -q tests/integration/test_api.py           # API routes in the API shell

# frontend
npm run lint
npm test                     # npx vitest src/utils for one folder, npx vitest --watch while editing
npm run build                # type check and production build
```

A one-off command works without opening the shell, e.g. `containers/fusion/docker-shell.sh pytest -q`.

### The system test

`scripts/check.sh e2e`:

1. takes a machine-wide lock (`flock` on `${XDG_RUNTIME_DIR:-$HOME}/.trustmerge-e2e.lock`), so two e2e runs on one
   machine start one after the other. Do not wrap the command in `flock` on that same file: it takes the lock itself;
2. starts its own Compose project, `<COMPOSE_PROJECT_NAME>-e2e` (`trustmerge-e2e` by default), on free host ports and
   with its own volumes, with `scripts/app.sh up` (the API, the review app, Redis and a worker), then
   `scripts/app.sh workers 2` for a second worker. It adds `containers/frontend/e2e/compose.e2e.yml`, which gives the
   API an empty in-memory review log, so every run starts with an empty review log at app start (the API system tests
   add one decision before Playwright runs) and `data/reviews` is never touched. It also gives the API and the workers
   one shared `/e2e` volume and gives the workers the small benchmark copy, a chunk size of 200 rows and their test
   hooks;
3. waits until `/api/health` answers on the app's port;
4. checks the jobs setting. It logs `e2e: jobs_enabled=<value>`, where the value comes from `TM_JOBS_ENABLED` (default
   `true`; `true`, `1`, `yes` and `on` mean true), and fails unless `/api/capabilities` reports the same value. With
   jobs on, it then waits up to a minute for `jobs_available` (a worker has registered with the queue), starts the
   second worker and waits for `/api/capabilities` to count 2 workers, and proves that the API and a worker share a
   writable `/e2e`: each writes a file that the other reads. With jobs off, these steps are skipped. Compose also reads `TM_JOBS_ENABLED` from `.env`, so check that file if the check fails;
5. runs the API's system tests (`pytest -q -m "not jev" tests/system` in the API's dev shell, with `TM_SYSTEM_API_URL`
   set to the running API, so they fail rather than skip when it does not answer). The `jev` marker is reserved for part
   JJ; current API system tests do not use it, and Jev tests will have their own pass;
6. runs `npx playwright test` in the `mcr.microsoft.com/playwright` image of the version `package.json` pins, on the
   project's Compose network (base URL `http://frontend`);
7. with jobs on, checks that the 3-chunk job left a `matching/merge.json`, then runs the restart test: three pytest
   calls with a Redis restart and a restart of the workers between them ([System tests of the job
   flow](#system-tests-of-the-job-flow)). The reports of the three calls are in `containers/api/test-results/` and are
   included in the CI summary and artifact. These steps are skipped when jobs are off, and when `TM_E2E_SYSTEM_ARGS`
   selects only Jev tests (`-m jev`, `-m 'jev'` or `-m=jev`);
8. removes that project's containers, network and volumes (`docker compose down -v`, only that project), whether or not
   the tests passed. If a step failed, it first prints the logs of the API, frontend, worker and Redis.

These variables change what it does:

| Variable | Meaning |
|---|---|
| `COMPOSE_PROJECT_NAME` | The project is `<this>-e2e` |
| `TM_JOBS_ENABLED` | `true` (default) or `false`: what the app must report (step 4) |
| `TM_E2E_NO_BUILD=1` | Start the images that are already built (CI builds them first) |
| `TM_E2E_SYSTEM_ARGS` | What pytest runs in the API system tests (default `-m "not jev" tests/system`) |
| `TM_E2E_ONLY` | Only the Playwright tests that match these words (file names or `--grep` options) |
| `TM_E2E_EXTRA_COMPOSE` | More Compose override files, separated by spaces |

It is not part of the default `scripts/check.sh` run, because it builds and starts the app (a few minutes the first
time: the worker image alone took 226 s to build cold, see the [worker README](../containers/worker/README.md#the-image-size-and-build-time)).
With the images built it takes about 10 minutes: the API system tests about 70 s, the Playwright tests under 2
minutes, and the restart test about 3 minutes.
It has its own project name and ports, so it does not stop an app you already had running with `scripts/app.sh up`.
Reports land in `containers/api/system-report.xml`, `containers/frontend/test-results/`
and `containers/frontend/playwright-report/`.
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
| 12 | On Sources, choose a CSV under **Preview another source (CSV)**, then press **Run the pipeline with this file** (use `containers/frontend/e2e/fixtures/upload_30.csv`) | The New job page, with the columns mapped from the preview. With jobs off, Sources shows one line that says so and no button |
| 13 | Pick **Company ID** as the ID column, name the source, press **Start the job** | The job page: the stages tick off (preparing, matching, merging, fusing, publishing), and it says how long it has taken. Reload the page: the job is still there |
| 14 | When it says **The run is ready.**, press **Open the run** | The Review screen for a run named `upload-<date>-<time>-<job id>`, with the new source in the run |
| 15 | On **One company**, type a name and press **Start the job** | The same job screen, and a new run with that company |
| 16 | Start a job with the source name `fail_once` (only when the worker's test hooks are on, as in this stack) | The job fails while fusing, the page says so in plain words, and **Retry** makes a job that succeeds |

Stop the app afterwards with `scripts/app.sh down`; the in-memory review log is discarded with it.
