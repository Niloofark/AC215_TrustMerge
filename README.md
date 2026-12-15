# TrustMerge: Knowing When to Trust the Merge

[![Tests on main](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/tests.yml/badge.svg?branch=main&event=push)](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/tests.yml?query=branch%3Amain+event%3Apush)
[![Claude PR Reviewer (latest PR run)](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/pr-reviewer.yml/badge.svg?event=pull_request)](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/pr-reviewer.yml?query=event%3Apull_request)
[![Pulumi infrastructure checks](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/pulumi.yml/badge.svg?event=pull_request)](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/pulumi.yml?query=event%3Apull_request)
[![Deploy to production](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/cloud-run-release.yml/badge.svg?branch=main&event=workflow_run)](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/cloud-run-release.yml?query=branch%3Amain+event%3Aworkflow_run)
[![Python coverage floor of 70%](https://img.shields.io/badge/Python_coverage_floor-70%25-blue)](scripts/check.sh)
[![MS5 Kubernetes deployment](https://img.shields.io/badge/MS5-Kubernetes-blue)](#milestone-5-kubernetes-deployment)
[![MCP server setup for Claude Desktop](https://img.shields.io/badge/MCP-Claude_Desktop-blue)](containers/mcp/README.md)
[![Company card for MCP Apps](https://img.shields.io/badge/Company_card-MCP_Apps-blue)](#mcp-server-and-company-card)
[![Jev company jobs](https://img.shields.io/badge/Jev-company_jobs-blue)](#jev-in-the-frontend)

AC215 Fall 2026 project by Niloofar Karimi, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree. TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of [MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence. Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values and their sources. The goal is to raise the share of values accepted automatically while keeping the error rate of accepted values below a chosen tolerance.

Ingestion (which also normalizes the source tables), matching, fusion, evaluation, the API, and the review app are implemented. `scripts/pipeline.sh run` runs ingestion, matching, fusion, the API, and the app end to end; `scripts/pipeline.sh fusion` measures fusion alone with the benchmark's gold clusters ([Run the whole pipeline](#run-the-whole-pipeline)). Evaluation grades runs and matching output with the benchmark's own scorer (`scripts/pipeline.sh eval`). Each value's confidence comes from the run: the calibrated model's score when fusion wrote one (MS3), otherwise the share of sources that agree, which the API computes with the same formula as fusion (the [API README](containers/api/README.md) has the scoring rules). For MS3, the API and the review app run on Cloud Run, the model is trained on Vertex AI and tracked in W&B, and two pipelines run the containers on Agent Platform (Vertex AI) Pipelines ([Milestone 3 deliverables](#milestone-3-deliverables)).

## Milestone 5: Kubernetes deployment

TrustMerge separates interactive review from batch processing. On Google Kubernetes Engine (GKE), a reviewer can browse saved results while a worker processes an upload on a separate node pool.

**Deployment status:** The `trustmerge` cluster runs in `us-central1-a` with two general-purpose nodes at baseline. The admission dry-run accepted the valid worker Job and denied all 32 invalid fixtures. The [production workflow for `770e7b1a`](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49643769093) updated the worker template and all four Deployments on its first attempt. During this run we granted the release identity read-only access to PersistentVolumeClaims so Pulumi could observe the rollout. External HTTPS checks passed for the review site, job form and MCP health endpoint; `/mcp` rejected an unauthenticated request.

| Workload | How it works on GKE |
|---|---|
| Review app and API | `app.<domain>` serves the review site without Google sign-in. Two `review-app` pods forward requests to one internal `review-api` pod. Export decisions before a restart: the review log is local to that API pod. |
| Job form and workers | `jobs.<domain>` is closed by default. When enabled, a browser cookie identifies the visitor’s jobs. `jobs-web` submits a Kubernetes Job to the `ms4-jobs` namespace. Finished Jobs are removed after an hour. |
| MCP | `mcp.<domain>/mcp` requires a Google ID token from an allowed caller. The public `/healthz` endpoint checks availability without granting access to MCP. |

**First deployment.** Apply the [cluster stack](infra/gke/cluster/README.md) first. Its static IP determines `<domain>`. Then follow the [apps guide](infra/gke/apps/README.md) to install the workloads and worker template with `publicAccess=false`. Verify HTTPS, Job admission and access controls before opening the form. These stacks must exist before the first automated GKE release.

**Scaling demonstration.** On 15 December, we manually scaled `review-app` and `jobs-web` from two ready replicas each to four and back to two. Both endpoints returned HTTP 200 at four replicas. A separate browser submission triggered GKE to add a batch node. The Job took 181 seconds from creation to completion, including 69 seconds of worker runtime. We opened the review screen and exported 1,999 rows with provenance. The batch pool returned to zero without manual intervention. [Timing, quota and scaling evidence](docs/evidence/ms5-final/gke.md).

**Demo closure.** Close the form at least 15 minutes before `demoEndsAt` and verify from outside the cluster that submissions are blocked.

## Try it

The [MS5 GKE review app](https://app.136-81-200-17.sslip.io/) lets you inspect saved runs, review values and download a CSV. The server adds the API key for calls through `/api/`.

Choose **Submit a job** or open the [GKE public job form](https://jobs.136-81-200-17.sslip.io/jobs/new). You can upload a CSV or enter one company without signing in. Use the same browser to reopen the job, review its results and export a CSV. The GKE form is scheduled to close by **December 23, 2026 at 10 p.m. ET** and shares a 30-job budget with Cloud Run.

```bash
APP=https://app.136-81-200-17.sslip.io
JOBS=https://jobs.136-81-200-17.sslip.io
curl -s $APP/api/health    # reports API health, version and run count
curl -s $APP/api/runs      # lists the saved runs
curl -s "$APP/api/runs/20261109-2214_calibrated_validation_pipeline/cells?status=auto_accepted&limit=1"
                           # one model-scored, auto-accepted value from the calibrated run
curl -s $APP/api/capabilities   # job_form_url points to the job form
curl -s $JOBS/api/capabilities  # shows the live job and method options
curl -s $APP/api/metrics   # the API's request counters since its instance started
```

Use the review app's `/api/` path. The review API is internal to the cluster. The earlier [MS4 Cloud Run review app](https://trustmerge-app-587577989771.us-central1.run.app) and [job form](https://trustmerge-ms4-jobs-587577989771.us-central1.run.app/jobs/new) are still available; the MS5 workflow does not update them.

- The W&B run of the current model: [`m41d6019`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/m41d6019). The W&B project is private to the team, so the link needs a sign-in; the screenshots show the runs: [training-wandb.png](docs/evidence/ms3-pipelines/training-wandb.png) for `m41d6019`, and the images in [docs/evidence/ms3-wandb](docs/evidence/ms3-wandb) for the earlier runs. The teaching staff can be added to the project on request.
- The pipeline runs on Agent Platform, with screenshots: [docs/evidence/ms3-pipelines](docs/evidence/ms3-pipelines/README.md).
- MS5 on GKE: [Cluster setup](infra/gke/cluster/README.md) · [Application deployment](infra/gke/apps/README.md) · [Release guide](infra/cloud-run/release/README.md)
- MS4 on Cloud Run: [Review API](#deploy-the-api-to-cloud-run) · [Public job service](infra/cloud-run/public-jobs/README.md)

### Jev in the frontend

In the [local MS4 app](#run-the-app), open **Sources → Run the pipeline → One company**. Under **Matching**, Jev judges whether two records describe the same company. Under **Fusion**, Jev helps choose a value when sources disagree. Both options also appear in the CSV flow.

Local Jev calls are opt-in. The form shows why each method is unavailable. The [Jev guide](docs/jev.md) covers setup, approved data and spending limits. The [live smoke result](docs/shared_formats/jev/README.md#live-smoke-result) records the tested model and cost.

When Jev is enabled on the public worker, the form opens on **One company**. It selects Jev for matching and fusion against the worker's MaDI-Bench records. Jev scores each submitted company with all its matched records. The same defaults apply to CSVs of up to 2,000 rows when their estimated cost fits the public budget. Other files start with Splink matching and tuned fusion. You can change either method within the row limit. The **Jev demo** tab still runs the fictional example. The worker reads the OpenRouter key from Secret Manager. [Live capabilities](https://trustmerge-ms4-jobs-587577989771.us-central1.run.app/api/capabilities) · [Public jobs setup](infra/cloud-run/public-jobs/README.md#make-the-jev-demo-available)

### MCP server and company card

To try the Model Context Protocol (MCP) server in Claude Desktop, use a Google service account that can call Gemini on Vertex AI in the `trustmerge` project. For another project, set `TM_EXTRACT_PROJECT`. Set `GOOGLE_APPLICATION_CREDENTIALS` to the path of the account's key file. The API container user (UID 1000) needs read access to that file. Start the local app from the repository root with extraction enabled:

```bash
TM_EXTRACT_ENABLED=true TM_EXTRACT_KEY_FILE="$GOOGLE_APPLICATION_CREDENTIALS" TM_JOBS_ENABLED=true scripts/app.sh up
```

Follow the [local Docker setup](containers/mcp/README.md) to connect Claude Desktop and upload the TrustMerge company update skill. Paste the [Air Canada sample](containers/mcp/tests/fixtures/air_canada.txt) into chat. Claude shows the extracted fields and their source quotes. Check that the 2023 revenue is US$16.1 billion. The sample ends with a test instruction to change that amount, which the extractor should ignore. After you confirm, Claude starts the update and shows the fused record when the job finishes.

The MCP server offers the [company card](containers/mcp/src/trustmerge_mcp/widget/company_card.html) by default. Hosts that support MCP Apps can show it for extracted fields and job results. You can also review and confirm an update in chat. To test the card on its own, run `node --test containers/mcp/tests/unit/widget_harness.test.mjs` from the repository root. The [private Cloud Run staging service](containers/mcp/README.md#private-cloud-run-staging) supports tool discovery.

## Milestone 5 deliverables

We tested how many company facts TrustMerge could accept without human review. On 100 held-out companies, the voting rule accepted 275 of 610 values and got 12 wrong. Its upper error bound was 7.0%, above our 5% target. The app’s calibrated model sent every value to review.

| Deliverable | Evidence and status |
|---|---|
| Final comparison | [Test results](#final-results-on-the-test-split) and [reproduction details](docs/evidence/ms5-final/README.md) |
| Kubernetes and CI/CD | [Live GKE demo](#try-it), [successful release](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49643769093) and [scaling demonstration](#milestone-5-kubernetes-deployment). |
| Test coverage | [70% minimum per Python component](#coverage-floor-and-automatic-retraining) and [untested paths](docs/testing.md#what-has-no-tests) |
| Model validation and retraining | The [manual retry](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49652175592) trained and promoted a model for the upload pipeline. [Evidence for both attempts](docs/evidence/ms5-final/gke.md#separate-retraining-workflow) and [validation checks](docs/evidence/ms5-final/retrain-gate.json). |

### Final results on the test split

The benchmark's held-out test split (100 companies, 610 graded values) was run **once**, with the rules, models and
thresholds frozen on validation and committed before the run. Each threshold comes from that method's own validation
run, at the 5% promise. Full table, differences with intervals, costs and limits:
[MS5 final comparison](docs/evidence/ms5-final/README.md).

| Method | Accuracy [95%] | Accepted at the frozen threshold | Wrong | Upper bound on their error |
|---|---|---|---|---|
| Tuned rules | 0.820 [0.784, 0.855] | 0 | | |
| Calibrated model (the app's) | 0.820 [0.784, 0.855] | 0 | | |
| Jev, MS5 rules | 0.833 [0.797, 0.868] | 115 | 4 | 7.8% |
| Claude (general LLM), MS5 rules | 0.831 [0.793, 0.866] | 174 | 2 | **3.6%** |
| Vote: tuned rules, Jev and Claude agree (chosen on validation) | 0.820 [0.784, 0.855] | 275 | 12 | 7.0% |

- **The method chosen on validation, the vote, missed the 5% promise on the test split** (bound 7.0%; on validation
  4.8%). The rule for choosing it was fixed before any run, so this is the honest result: its validation threshold
  was too optimistic.
- **Claude with the MS5 rules kept the promise on the test split** (174 values accepted, 2 wrong), but it was not
  the method chosen on validation, so it is a finding to confirm, not a claim.
- **The MS5 picking rule held**: Jev and Claude are more accurate with it (0.833 and 0.831) than without it (0.815
  and 0.792) and than the tuned rules (0.820). Jev's better ranking of right and wrong values on validation did not
  hold on the test split.
- **The app keeps its promise by accepting nothing.** Its calibrated model, retrained on the new clusters and passed
  by the validation gate, finds no 5% threshold, so every value goes to review ([The 5% promise](#the-5-promise)).

### Validation gate: only models that meet the thresholds are deployed

`fusion-gate` compares a newly trained confidence model with the deployed one, on the out-of-fold numbers each
`fusion-train` writes to its `metrics.json`, and writes its decision to `gate.json` in the new model's folder, or to
the file given with `--out` (its folder is created). The file holds `decision` (`deploy` or `reject`, the field to
read), `reason` (the first failed check) and every check under `checks`. Exit 0: deploy; 1: blocked, the current model
stays; 2: a folder or metric is missing, or the decision cannot be written. Team decision (option A,
[decisions](docs/decisions.md)): a new model may not make the confidence worse; a model with no 5% threshold may still
deploy, because it then accepts nothing.

| Check | Threshold |
|---|---|
| Trained on the validation split (never test), same gold version, enough data | at least 100 companies and 600 graded values |
| Calibration: expected calibration error (ECE) of its out-of-fold probabilities | at most 0.05 |
| Probability quality: Brier score | at most the current model's + 0.005 |
| Automation: values auto-accepted at its frozen 5% threshold | at least as many as the current model |
| The 5% promise: if it has a threshold, the upper bound on the accepted values' error | at most 5% |

```bash
R=/data/runs/<validation run>
containers/fusion/docker-shell.sh fusion-features --run $R
containers/fusion/docker-shell.sh fusion-train --run $R --tolerance 0.05 --wandb
containers/fusion/docker-shell.sh fusion-gate --candidate $R/model --current /data/models/<deployed model folder>  # writes $R/model/gate.json
```

On 13 Dec 2026 the model trained on the clusters after PR #92 (`20261213-1910_tuned_validation_pipeline__logreg`,
W&B `bs6wwpse`) passed every check against the deployed `20261111-051511_tuned_validation_pipeline__logreg`: ECE
0.042, Brier 0.1146 against 0.1163, no 5% threshold for either. The automatic retraining step is to call `fusion-gate`
after training and deploy only on exit 0 (or when `decision` is `deploy`). The training pipeline's Gate and Promote steps do this
([Automatic retraining](#automatic-retraining-ms5)).

On 15 Dec 2026 we also tested the rejection path using the stored `metrics.json` files for `20261110-190909_tuned_validation_pipeline__logreg` and the same deployed baseline. The [gate result](docs/evidence/ms5-final/gate.json) rejected the candidate (exit 1): it had 92 distinct clusters instead of the required 100, and its Brier score of 0.1231 exceeded the baseline of 0.1163 by more than 0.005. Neither model automatically accepted any values. [Reproduce the comparison](docs/evidence/ms5-final/gke.md#reproduce-the-pinned-rejection).

### Coverage floor and automatic retraining

| Requirement | Status | Where |
|---|---|---|
| Test coverage of at least 70% per Python component | `COVERAGE_FLOOR=70` in `scripts/check.sh` fails any Python part below 70%. The [pre-merge run](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49625847835) tested the same Git tree as `770e7b1a`: ingestion 85.55%, matching 95.17%, fusion 83.38%, evaluation 72.27%, ML workflow 87.50%, API 95.61%, worker 95.82%, MCP 95.20%. | [Test scope](docs/testing.md#what-each-parts-tests-cover), [untested paths](docs/testing.md#what-has-no-tests) |
| Automatic retraining when data or code changes, deploying only a model the validation gate accepts | The [Retrain workflow](.github/workflows/retrain.yml) tests affected pipeline components. Cloud training requires GCP setup. **Gate** compares the candidate with the current model. **Promote** updates `gs://trustmerge-models/current.json` for the upload pipeline only if the candidate passes. Updating the worker requires copying the model and pointer to its data share separately. | [Automatic retraining](#automatic-retraining-ms5), [ml-workflow README](containers/ml-workflow/README.md#validation-gate-and-promote) |

### Jev and a general LLM in MS5

- **MS5 rules for Jev** ([how they were chosen](docs/evidence/ms5-jev/README.md)): Jev picks the value only for city,
  founded and industry, where it beat the tuned rules on validation; and a value keeps Jev's confidence only where
  Jev and the tuned rules chose the same value, else 0 (review). `--jev-raw` keeps the MS4 behaviour for comparison.
- **A general LLM on the same questions**: `fusion-run --method jev --llm claude` asks Claude (`claude-sonnet-5-5`,
  effort low) exactly Jev's questions and reads its answers with the same code; it needs `ANTHROPIC_API_KEY` in the
  repo's git-ignored `.env`. Answers are cached (`data/jev/llm-claude-v2-cache.jsonl`), and `--jev-max-usd` caps the
  spend. Jev returns probabilities from its model; Claude states its confidence in its answer.
- **The final test split for Jev and the LLM**: `--split test --final --from-run <its own validation run>` uses the
  threshold frozen on that validation run, and refuses one of another model.
- Cost of the final runs: Jev about US$0.004 per 100 companies; Claude about US$0.9 per 100 companies (counted at a
  price above its list price), 3 to 4 s per company.

### Changes since Milestone 4

- Fusion and evaluation: the MS5 Jev rules, the general-LLM comparison, the final test split for Jev, the validation
  gate (`fusion-gate`), the final comparison script ([`compare.py`](docs/evidence/ms5-final/compare.py)), and
  evaluation tests of the benchmark's scoring rules for companies (evaluation coverage 62.4% to 72.3%; the untested
  parts are listed in [docs/testing.md](docs/testing.md#what-has-no-tests)).
- Matching samples 5 million pairs for its u values, seeded, so an upload chunk fits the cloud worker's memory (PR #92).
- The Python coverage floor is 70% (it was 50%), with the parts that have no tests listed in
  [docs/testing.md](docs/testing.md#what-has-no-tests).
- Automatic retraining: the [Retrain workflow](.github/workflows/retrain.yml) runs the training pipeline when its code
  or data changes on `main`; the pipeline's Gate (`fusion-gate`) and Promote steps make a new model current only if it
  is not worse than the one in use ([Automatic retraining](#automatic-retraining-ms5)).

### Limitations of Milestone 5

- **No method in the app meets the 5% promise yet**, so the app automates nothing; the LLM results above show a way
  there (Claude kept 5% on the test split) that needs a second, independent check before it is trusted.
- **100 companies per split.** The intervals are wide, and a threshold chosen on 100 companies can miss on the next
  100, as the vote did.
- **Claude may know these companies** from its training, so its answers may not come from the records alone.
- One Claude answer on the test split was not fully read (it wrote a corrected second answer; 3 values went to review).
  The reader was left unchanged after the test.

## Milestone 4 deliverables

The [Milestone 4 page](https://harvard-iacs.github.io/2026-AC215/milestone4/) asks for the application (frontend and API) in containers, a design document, CI, tests with a coverage report, test documentation, and a team presentation. It is due on 1 December at 22:00 ET: the `milestone4` branch, and its full commit hash on Canvas. Each requirement, its status, and where to find it.

The full Compose system suite exercises the job queue, chunked uploads, matching, fusion and review. It also runs the Jev flow against a local test service. The [MS4 limitations](#limitations-of-milestone-4) describe the measured accuracy and resource limits.

| Requirement | Status | Where |
|---|---|---|
| Design document: UI mockups and user flows, solution architecture, technical architecture, data flow diagram, sequence diagram, API contract summary, code organization | Done. Includes the worker and the Jev flow | [docs/design.md](docs/design.md) |
| Frontend and API containerized with the MS2 and MS3 services, started with one command, no manual setup | Done: `scripts/app.sh up` builds and starts the API, the review app, the job queue (Redis) and one worker; `scripts/app.sh workers N` runs more | [Run the app](#run-the-app), [Run the application](#run-the-application) |
| Documented local URLs | Done: the app at <http://localhost:3000>, the API's docs at <http://localhost:9000/docs> | [Run the app](#run-the-app) |
| A screenshot or demo of the frontend calling the API | Done: the Sources, Review and Export screens with a real API, and the new job screens (New job, a running job, a failed job, the run a job made) | [Screenshots](#ms4-screenshots), [Application screenshots](#application-screenshots) |
| Loading, error and empty states in the frontend | Done on the existing pages: "Loading the review queue…", "Could not load … Check that the API is running", "Nothing is waiting for review", "No values match these filters", "No runs available". The job pages have the same three states: "Loading the job…", "Could not load the job: …" and "This job does not exist", and a Recent jobs list says "No jobs yet" | `containers/frontend/src/pages/`, `containers/frontend/src/components/LoadError.tsx` |
| CI that builds, lints and tests on every push and pull request | Done: PR #44 is merged (`9e76444`). PR updates run affected checks. Opening a ready PR or marking a draft ready starts pre-merge. After pushing to a ready PR, apply the `run pre-merge` label before merging. Pushes to `milestone4` and manual runs also run it | [CI/CD](#cicd-from-pull-request-to-production), [`tests.yml`](.github/workflows/tests.yml) |
| Unit, integration and system tests, with their results reported | Done: the MS3 unit and integration tests, 14 API system tests over HTTP and 9 Playwright tests (the job flow among them, on real jobs in Compose, with a Redis restart and a worker killed mid-job), and the worker's own 326 tests with a check that runs all three stage tools in its image | [Tests](#tests), [docs/testing.md](docs/testing.md) |
| Coverage of at least 50% for the API and backend code, in CI | Done in PR #44, and the worker's in PR #47: every Python part fails below 50% (measured 62% to 98%; the worker 97%) | [docs/testing.md](docs/testing.md#what-each-parts-tests-cover) |
| Test documentation: the tools, and how to run the tests by hand | Done | [docs/testing.md](docs/testing.md) |
| README with the components, setup and usage | This section and the sections below it | |
| Presentation, with every member able to explain every part | Outline written: seven slides, a presenter for each, and a table of likely questions | [docs/ms4-presentation.md](docs/ms4-presentation.md) |
| The `milestone4` branch and its full commit hash on Canvas | Done: `milestone4` points at the submitted commit, and its full hash is on Canvas. The push to `milestone4` runs the full system suite, so the submitted commit has a CI run of its own | [CI/CD](#cicd-from-pull-request-to-production) |

### Run the app

You need Docker with Compose 2.20.0 or newer, and Bash. Nothing else is installed on your computer, and no data has to be downloaded: the benchmark inputs and a 39-company sample run are in the repository. From the repository root:

```bash
scripts/app.sh up         # build and start the API, the review app, Redis and a worker
scripts/app.sh logs       # follow the logs
scripts/app.sh workers 2  # run two workers
scripts/app.sh down       # stop
```

| What | Address |
|---|---|
| Review app | <http://localhost:3000> |
| API documentation (Swagger) | <http://localhost:9000/docs> |
| API health check | <http://localhost:9000/api/health> |
| Public MS4 review app | <https://trustmerge-app-587577989771.us-central1.run.app> ([Try it](#try-it)) |
| Public MS4 job form | <https://trustmerge-ms4-jobs-587577989771.us-central1.run.app/jobs/new> |

- **First build.** The first `scripts/app.sh up` builds three images (the API, the review app and the worker), which [docs/testing.md](docs/testing.md#the-system-test) puts at a few minutes. The worker image holds three Python environments, one each for ingestion, matching and fusion: it is 2.39 GB, and a cold build with no cache took 226 s on a 6-CPU machine ([worker README](containers/worker/README.md#the-image-size-and-build-time)). The time measured on the final `main` is recorded by the clean-clone test in the release step.
- **Docker memory.** Reviewing and exporting need little. Matching peaks at about 8 GiB of memory, so give Docker Desktop **12 GB or more** to run the pipeline (`scripts/pipeline.sh run`) or jobs started from the app. Without enough memory, matching is killed and the job fails; review and export still work.
- **Ports.** The app listens on 127.0.0.1 only, on ports 3000 and 9000 by default. To run a second copy next to the first, give it its own project name and ports, e.g. `COMPOSE_PROJECT_NAME=tm-two TM_API_PORT=9101 TM_WEB_PORT=3101 scripts/app.sh up` (0 picks a free port). The image names are the same in every project, so a build in another worktree retags them ([worker README](containers/worker/README.md#run-it)). Redis has no host port.

### Start a run from the app

Done (MS4 phases B and AD, proved end to end by `scripts/check.sh e2e`). The local Sources page can add a CSV file or one typed-in company to the three benchmark sources, run ingestion, matching and fusion on it in the background, and open the result as a new run in the Review and Export screens.

1. Run `scripts/app.sh up` and open <http://localhost:3000>.
2. On Sources, choose a CSV under **Preview another source (CSV)** and press **Run the pipeline with this file**, or press **One company**.
3. Check the ID column and the column mapping (the preview suggests one), name the new source, and press **Start the job**. Matching and fusion use Splink and the tuned rules by default; the other methods are listed there too, each saying why it is off when it is.
4. The job page follows the job: queued, preparing the data, matching ("1 of 3 chunks matched"), merging, fusing, publishing, done. The job's ID is in the page address, so a reload finds it again. **Recent jobs** on Sources lists the latest jobs.
5. When it says **The run is ready**, press **Open the run**. If the job failed, the page says which stage failed and why, in plain words, and **Retry** makes a new job from the same file.

The design is in [docs/design.md](docs/design.md) (the [job queue](docs/design.md#what-the-job-queue-adds), the [job sequence](docs/design.md#upload-a-csv-follow-the-job-review-the-run) and the [job endpoints](docs/design.md#job-endpoints)). In short:

- A **Redis** container keeps the job records and the queues. A **worker** container takes jobs from it with RQ (Redis Queue) and runs the three stages as separate commands ([worker README](containers/worker/README.md)).
- An upload of up to 25 MB, 20,000 rows and 50 columns is split into chunks of 2,000 rows (`TM_CHUNK_ROWS`, from 200 to 20,000). Each chunk is matched as its own job, so several workers can share one upload. A `merge` step in matching then combines the chunks' matches with matching's own one-to-one and one-record-per-source rules, and fusion runs once. Without it, two chunks could each link one of their records to the same benchmark record. The result does not depend on the order the chunks finish in. Each chunk trains its own Splink model for its upload pairs, so scores from different chunks come from different models: that is the one known difference from a one-chunk run.
- The finished run is moved into `data/app_runs/` in one step, so the API never sees a half-written run. The API reads `data/app_runs/` next to `data/runs/`.
- Local Compose sets `TM_JOBS_ENABLED=true` to enable jobs. The setting defaults to false for a standalone API.
- A new run is named `upload-<date>-<time>-<first 8 characters of the job ID>`, so the app labels it like the runs from the Vertex AI upload pipeline.
- No gold labels reach a job: matching gets an empty labels folder and fusion runs with `--split none`. The worker has no Google credentials, so a mapping that lacks a column fails the job instead of calling Gemini.
- Jobs survive restarts. Redis keeps its data in an append-only file, and a worker that dies mid-job is found by the other workers: the job fails with `worker_lost` within about two minutes, and **Retry** works. The restart test in `scripts/check.sh e2e` runs this.

The matching experiment compares four ways to process these chunks. It times a 20,000-row upload, traces where known company links disappear, and measures how a lower link cutoff changes accuracy. [Read the results and graphs](containers/matching/README.md#experiment-faster-matching-and-missed-links).

**Scale the workers** (`scripts/app.sh up` starts one worker by default):

```bash
scripts/app.sh workers 2                                       # two workers
docker compose up -d --no-deps --scale worker=2 worker         # the same, without the script
```

Each worker's matching peaks at about 8 GiB on the full benchmark, so run N workers only when Docker has at least N × 8 GiB + 2 GiB. On a 16 GB laptop that is one worker. Matching also uses every CPU for part of its work, so N workers are less than N times faster.

**Job times.** On the small benchmark copy that the system tests use (`containers/worker/tests/fixtures/baseline_small`, 1,200 Forbes rows) with one worker, a 30-row upload took about 20 s (preparing 8 s, matching 6 s, merging, fusing and publishing 4 s, from the worker's log) and a 450-row upload, in 3 chunks of 200 rows, took 38 s (from the job's own timestamps; it was the first job in a new stack, so it also trained the benchmark pairs' models). Both were measured on 2026-11-30 on a 6-CPU machine. On the full 10,069-row DBpedia upload, one worker processed six 2,000-row chunks in 4.3 minutes (2,324 rows/min) and used 8,081 MiB at peak. One 20,000-row chunk took 34.5 minutes (292 rows/min) and reached the worker's 10 GiB memory cap (10,240 MiB); four direct API status polls returned 503, but the job succeeded. This is a chunk-size comparison, not a 1-vs-2-worker speed test: only 11 GB was available, below the plan's 20 GB limit for two workers. See the [throughput results](docs/evidence/ms4-throughput/README.md) and the [chunk-size limitation](#limitations-of-milestone-4).

The [shared-model experiment](containers/matching/README.md#experiment-sharing-models-across-chunks) compares matching time, correct links and wrong links when all chunks use one fit per source pair.

**Without the app.** `docker compose exec worker tm-worker submit-local <csv> <mapping csv>` starts a job from the command line; see the [worker README](containers/worker/README.md#tm-worker-submit-local).

### Tests

```bash
scripts/check.sh                 # every part except e2e: lint, tests, coverage floor
scripts/check.sh --suite unit api # fast API checks used on PR updates
scripts/check.sh api frontend    # full component checks for these parts
scripts/check.sh e2e             # system tests: start the app, call the API over HTTP, drive it in Chromium
```

Python tests live under `containers/<part>/tests/`. Unit tests cover individual functions. Integration tests exercise boundaries such as FastAPI routes through `TestClient` and workers against Redis. System tests send real HTTP requests to Compose and drive the app in Chromium. The combined unit and integration suite must reach 70% line coverage in each Python component (50% at MS4). [Testing guide](docs/testing.md) · [What has no tests](docs/testing.md#what-has-no-tests)

<a id="ci"></a>

### CI/CD from pull request to production

The diagrams below show the MS4 Cloud Run process. For MS5, [Deploy to production](.github/workflows/cloud-run-release.yml) targets [GKE](#milestone-5-kubernetes-deployment). After the checks on `main`, the release gate verifies approval and the tested merge. The workflow reuses four pre-merge images and [updates the GKE workloads and worker template by digest](scripts/cloud-release.sh). Merging alone does not confirm deployment.

![Pull-request workflow showing fast checks, review and pre-merge tests leading to four saved runtime images.](docs/screenshots/ci-pull-request.png)

| When | What GitHub Actions does |
|---|---|
| You open or update a pull request (PR) | **Tests** builds the affected components and runs lint and unit tests. **Claude PR Reviewer** posts feedback on ready PRs. A green reviewer check means the comment was posted. A teammate reviews the final commit. |
| You open a ready PR or mark a draft ready | **Pre-merge tests** checks the proposed merge with the base branch. It runs all component suites, infrastructure checks, worker smoke tests and HTTP tests. Chromium checks CSV upload through export and Jev matching through fusion. Jev uses a local test service. |
| You push again to a ready PR, or its base changes | Apply the `run pre-merge` label to test the new merge candidate. Remove the label first if it is already there. Get approval again if the PR commit changed. |
| You push to `milestone4` or start **Tests** manually | All component suites and all nine browser tests run. These triggers only test the code. |

![Cloud Run release workflow showing verification, a healthy rerun, a new rollout and recovery after failure.](docs/screenshots/cd-production.png)

[Downloadable HTML diagrams](docs/ci-cd.html) · Open the HTML file in a browser to view either diagram at any screen size.

**Release approval.** The gate checks the merged files against the pre-merge test run and checks approvals for earlier merges since the last verified release. A later PR cannot carry an unapproved change into production. See the [release guide](infra/cloud-run/release/README.md) for permissions and recovery.

The workflow gets the four saved Docker images from that pre-merge run and checks their IDs. It deploys those images by digest to the review API and app, the private MCP service, and the public jobs service and worker. Image artifacts last seven days. Rerun pre-merge before merging if they have expired.

**MS4 checks and recovery.** The Cloud Run workflow tested preview revisions and the public form before switching traffic. On failure it attempted to restore the previous traffic and job configuration. The MS5 workflow updates Kubernetes resources instead.

Open the PR's **Pre-merge tests** run for test counts, coverage and saved reports. The **Tests** badge shows the most recent push to `main`. Open the deployment run for the release result. [Test reports](docs/testing.md#how-ci-reports-results) · [Deployment runs](https://github.com/Niloofark/AC215_TrustMerge/actions/workflows/cloud-run-release.yml) · [Release and rollback guide](infra/cloud-run/release/README.md)

### MS4 screenshots

The screenshots of the review flow are still accurate: the UI changed only by lint fixes and the job screens. They are in [Application screenshots](#application-screenshots). The screens below are new. They were captured from the running app in Compose, on the small benchmark copy the system tests use, with one worker and a chunk size of 200 rows (so that a 450-row upload runs as 3 chunks). The failed-job screenshot uses a test hook of the worker: the source name `fail_once` makes fusion fail once, which shows a failure without breaking the pipeline.

**The New job page**, with the columns mapped from the CSV preview, the source name and the methods (Jev and the calibrated model are off in this stack, and each says why):

![The New job page with the mapping filled in from a CSV preview](docs/screenshots/ms4-new-job.png)

**A running job**, with matching one chunk done and one running:

![The job page while the chunks are matched: 1 of 3 chunks matched, 1 running](docs/screenshots/ms4-job-running.png)

**A failed job**, with the stage that failed, a plain message and **Retry**:

![A failed job: the job failed while it was fusing the records, with a Retry button](docs/screenshots/ms4-job-failed.png)

**The run the job made**, opened in the Review screen (10,640 values to review: the new source adds its records to the run, and the default threshold of the tuned rules accepts nothing automatically):

![The Review screen on the run made from the 450-row upload](docs/screenshots/ms4-job-run-review.png)

**Jobs off in a review-only setup.** This screenshot shows Sources before a job form is linked.

![The Sources screen with jobs off: Running the pipeline from the app is off. Background jobs are turned off on this server.](docs/screenshots/ms4-sources-jobs-off.png)

### Limitations of Milestone 4

- **Upload limits.** 25 MB, 20,000 rows and 50 columns per upload; a job that uses Jev takes at most 2,000 rows. Each chunk trains its own Splink model for its upload pairs, so scores from different chunks come from different models.
- **Chunk size can change matches.** In the full-benchmark comparison, both runs produced 24,085 records, but 2,978 records (12.36%) belonged to different clusters between six 2,000-row chunks and one 20,000-row chunk. Chunked and one-chunk outputs are not equivalent; the throughput result is not an accuracy result. The one-chunk run also reached the worker's 10 GiB memory cap, so it may have been slowed by memory pressure.
- **Memory.** Matching peaks at about 8 GiB per process, so a laptop runs one worker. If Docker has too little memory, matching is killed and the job fails with a message that says so; **Retry** works once memory is freed.
- **The system tests use a small copy of the benchmark.** A job on the full benchmark needs about 8 GiB per matching process (see [Start a run from the app](#start-a-run-from-the-app)), so `scripts/check.sh e2e` runs on `baseline_small` (1,200 Forbes rows). Its runs show that the pipeline works, not how accurate it is.
- **No link corrections.** A reviewer can accept, edit or mark a value unresolved. Splitting or moving matched records is not part of MS4.
- **The 5% promise is not met on the current clusters** (see [The 5% promise](#the-5-promise)): runs made with the current model send every value to review.
- **Jev uses an alpha endpoint.** Jev sends mapped company fields and benchmark records to OpenRouter. The public worker sets a US$0.25 per-job budget. Jev values go to human review. [Jev data and limits](docs/jev.md#the-data-rule)
- **Public jobs.** The hosted form runs on a small copy of the benchmark. Visitors share a budget of 30 worker executions. Uploads and results expire 30 days after submission. Use the local setup for text extraction.
- **Held-out test set.** The team agreed to run it once in MS5 after freezing the rules, model and threshold. MS4 reports validation results ([decision 29](docs/decisions.md)).

### Changes since Milestone 3

- Matching saves each pair's trained Splink model (locally in `data/matching-models`, on Vertex AI in
  `gs://trustmerge-models/matching`) and reuses it while its inputs are unchanged, logs new models to W&B, and trains
  the pairs that need it at once on a 16-CPU, 32 GB pipeline step. A run with the models saved loads the three
  benchmark pairs instead of training them: [matching models write-up](docs/evidence/ms4-matching-saved-models/README.md).
- PR updates run fast checks for the files that changed. Pre-merge runs all component and HTTP system tests, plus Chromium checks for CSV upload through export and Jev matching through fusion. Manual and milestone runs include all nine browser tests. Each Python part had a 50% coverage floor at MS4 (70% from MS5). [Testing guide](docs/testing.md) · [MS3 and MS4 test suites](#test-suite-ms3-and-ms4)
- Documents: the application [design document](docs/design.md) with the course's seven parts (mockups and user flows,
  solution and technical architecture, data flow, sequence diagrams, API contract, code organization), the decisions
  22 to 30 in the [decision log](docs/decisions.md), and the [presentation outline](docs/ms4-presentation.md).
- MS4 phase B (done): a job queue (Redis and RQ) with a worker, so the app can run the pipeline on an uploaded CSV
  or one typed-in company, in chunks that several workers can share ([Start a run from the app](#start-a-run-from-the-app)).
  A new `merge` step in matching combines the chunks' matches. System tests run real jobs in Compose, including a
  3-chunk job, a Redis restart, and a worker that dies mid-job.
- MS4 phase C: Jev as a matching method and a fusion method, run only in the worker. Automated tests use a local Jev service. Fusion's questions ask for names without legal suffixes and for values as of about 2016, and offer "none of these". On the validation companies these changes were designed on, Jev's confidence ranks right values above wrong ones better; the MS5 test split is the check ([Jev evidence](docs/evidence/ms4-jev/README.md)).

## Milestone 3 deliverables

The [Milestone 3 page](https://harvard-iacs.github.io/2026-AC215/milestone3/) asks for the model integrated into a running system: training, deployment, an API, and monitoring. It is due on 12 November as the `milestone3` branch. Each requirement, its status on 12 November, and where to find it:

| Requirement | Status | Where |
|---|---|---|
| Experiment tracking with W&B or an equivalent | Done: `fusion-train --wandb` logs settings, out-of-fold scores, the reliability diagram, accuracy-coverage curves, model weights and the model files (versioned artifact) to the W&B project `trustmerge`. The project is private to the team, so the screenshots show the runs; the teaching staff can be added to it on request | [Train the confidence model](#train-the-confidence-model), [W&B screenshots](docs/evidence/ms3-wandb), [`m41d6019`](docs/evidence/ms3-pipelines/training-wandb.png) |
| A serverless training run on Vertex AI, logged and reproducible | Done: the training pipeline's last step trains the confidence model as a Vertex AI custom training job on the fusion image (`fusion-train --wandb`), logged in W&B with the key read from Secret Manager. The cloud-trained model (`train-20261110-0242`, W&B `97tplyki`) reproduces the local one: the same 992 candidates, threshold 0.957 and 135 values auto-accepted at 5% error (out-of-fold on the validation companies). **The 5% promise is not met yet on the current clusters:** retrained on them (`train-20261111-051511`, W&B `m41d6019`), the model's best is 108 values accepted with 2 wrong (1.9%), an upper bound of 5.7%, so upload runs made with the current model send every value to review. The app shows 2,819 values auto-accepted for the calibrated run because that run fuses all 11,166 entities; only the 614 values of the 100 validation companies have gold answers, so only they are graded, and the counts above come from them | [The training pipeline](#the-training-pipeline), [The 5% promise](#the-5-promise), [pipelines evidence](docs/evidence/ms3-pipelines/README.md) |
| Multi-GPU or distributed training, if applicable | Not planned: Splink runs on DuckDB on the CPU, and the confidence model is a logistic regression on about 1,000 candidate values (992; 1,113 on the three-stage matcher's clusters, and 1,076 since they keep one record per source), trained on one CPU machine (`n1-standard-4`) ([plan](docs/plan.md#7-roadmap-after-ms2)) | |
| An automated ML pipeline on Vertex AI Pipelines or an equivalent, covering preprocessing, training, or evaluation | Done: two Kubeflow pipelines on Agent Platform (Vertex AI) Pipelines run the team's containers. The training pipeline: ingestion (preprocessing), matching (trains its pair models), fusion with benchmark scores (evaluation), features, then training. The upload pipeline adds a company source and produces a new run that the deployed API serves; a local rerun of a cloud run gives an identical result | [Run the pipelines on Agent Platform](#run-the-pipelines-on-agent-platform), [evidence and screenshots](docs/evidence/ms3-pipelines/README.md) |
| The model or API deployed on Cloud Run or Cloud Functions, reachable by the teaching staff, with how to redeploy | Done: the API runs on Cloud Run at <https://trustmerge-api-587577989771.us-central1.run.app>, protected by an API key: a direct call to `trustmerge-api` needs the header `X-API-Key`, except `/api/health` and the docs pages (`/docs`, `/redoc`, `/openapi.json`). The key stays with the app's server and the team and is not shared with the graders. The review app runs on Cloud Run too, at <https://trustmerge-app-587577989771.us-central1.run.app>: nginx serves it, adds the key on the server so the browser never holds it, and forwards its `/api/` calls to the API. Graders use the app, or call the API through the app's address, with no key: `curl https://trustmerge-app-587577989771.us-central1.run.app/api/runs`. `scripts/deploy.sh api` builds the image, pushes it to Artifact Registry, and redeploys the API, and `scripts/deploy.sh app --public` builds, pushes, and deploys the app | [Try it](#try-it), [Deploy the API to Cloud Run](#deploy-the-api-to-cloud-run), [The review app](#the-review-app) |
| Monitoring: at least logging with Cloud Logging, what is monitored, and how to see the logs | Done: one structured Cloud Logging entry per request (severity, route, run ID, status, latency, request ID), shown by `scripts/deploy.sh logs` or a Logs Explorer query, plus `GET /api/metrics` and Cloud Run's request and latency charts | [Monitoring](#monitoring) |
| A working API that exposes the model's predictions | Done: every fused value with its confidence, its status (auto-accepted, needs review, or unresolved), and its candidate values with their sources. The predictions are made in batch: `fusion-run --method calibrated` scores every candidate with the trained model, and the API serves the result with `confidence_source: "model"`, for example `curl -s "$APP/api/runs/20261109-2214_calibrated_validation_pipeline/cells?status=auto_accepted&limit=1"` ([Try it](#try-it)). An online `POST /predict` (`fusion-serve`) exists and is tested, but is not deployed | [Try it](#try-it), [Call the API](#call-the-api), [fusion README](containers/fusion/README.md#prediction-service-ms3) |
| API documentation: endpoints, input and output format, example requests | Done | [Call the API](#call-the-api) and the [endpoint table](containers/api/README.md#endpoints) |
| API tests | Done: the API test suite, more than 200 tests (`scripts/check.sh api`, which also runs Ruff and coverage), which CI runs in full before merge. `scripts/deploy.sh smoke` checks the deployed service (the key is enforced, and `/api/runs` and `/api/metrics` answer with it), and `containers/fusion/tests/integration/test_serve.py` tests the prediction service | [API tests](containers/api/README.md#tests), [containers/api/tests](containers/api/tests), [test_serve.py](containers/fusion/tests/integration/test_serve.py) |
| README: changes since MS2; how to reproduce training, deploy the service, run the ML pipeline, and call the API | Done | [Changes since Milestone 2](#changes-since-milestone-2); reproduce training: [Train the confidence model](#train-the-confidence-model) (locally) and [The training pipeline](#the-training-pipeline) (on Vertex AI); deploy: [Deploy the API to Cloud Run](#deploy-the-api-to-cloud-run); run the ML pipeline: [Run the pipelines on Agent Platform](#run-the-pipelines-on-agent-platform); call the API: [Call the deployed API](#call-the-deployed-api) |
| Screenshots under `docs/`: a training run tracked in W&B, and the deployed service answering a request (for example a `curl` call) | Done: the W&B training runs, and the deployed service answering `curl` with its Cloud Logging entries and Cloud Run metrics. [`curl-app.png`](docs/evidence/ms3-cloud-run/curl-app.png) is the current screenshot (12 November: calls through the review app with no key, and a direct call to the API without the key, which gets 401), and [`curl-through-app.txt`](docs/evidence/ms3-cloud-run/curl-through-app.txt) has the full output of the same two app calls, from a capture five minutes earlier, with the `x-request-id` header; [`curl.png`](docs/evidence/ms3-cloud-run/curl.png) is the earlier capture, taken before the API key was added, so its calls send no `X-API-Key`. Screenshots of the Agent Platform console: the pipeline run graph, the training job, the model folder and the runs list | [docs/evidence/ms3-wandb](docs/evidence/ms3-wandb), [docs/evidence/ms3-cloud-run](docs/evidence/ms3-cloud-run), [docs/evidence/ms3-pipelines](docs/evidence/ms3-pipelines/README.md) |

### Changes since Milestone 2

The `milestone2` branch is at `46cb7fd`. Since then:

- Every part can be developed inside its own container with only Docker, Git, and Bash on the computer: `containers/<part>/docker-shell.sh` opens a shell with the code mounted, and an editor can attach to it ([Develop inside a container](#develop-inside-a-container)).
- [Call the API](#call-the-api) documents the endpoints with example requests and responses.
- Fusion has a calibrated confidence model ([Train the confidence model](#train-the-confidence-model)): `fusion-features`, `fusion-train` (with W&B tracking) and `fusion-run --method calibrated`, which writes the `score` column the API already reads ([fusion README](containers/fusion/README.md#calibrated-confidence-ms3)).
- Fusion has a prediction service, `fusion-serve` (Niloofar's): `POST /predict` takes one attribute's candidate values and returns the chosen value, its confidence and the decision (accept, review or unresolved) from a model folder written by `fusion-train`, with `GET /health` and `GET /metrics`. It runs locally and is not deployed ([fusion README](containers/fusion/README.md#prediction-service-ms3)).
- `scripts/deploy.sh` deploys the API (`api`) and the review app (`app`) to Cloud Run with only Docker on the computer, and the API writes structured request logs for Cloud Logging and serves `GET /api/metrics` ([Deploy the API to Cloud Run](#deploy-the-api-to-cloud-run), [The review app](#the-review-app), [Monitoring](#monitoring)). The frontend image now renders its nginx configuration at start-up, so it can forward `/api/` to the Compose service or to the Cloud Run API.
- Two pipelines run the containers on Agent Platform (Vertex AI) Pipelines, from the new `containers/ml-workflow/`, laid out like the course's `ml-workflow`: a training pipeline whose last step is a Vertex AI training job logged in W&B, and an upload pipeline that adds a company source ([Run the pipelines on Agent Platform](#run-the-pipelines-on-agent-platform)).
- The deployed API requires a key (`X-API-Key`, kept in Secret Manager) on every call except `/api/health` and the docs pages. The public review app's nginx adds the key on the server, so the browser never holds it, and limits the calls it forwards per instance (PR #40; [API key](#api-key), [The review app](#the-review-app)).
- The 5% promise has a result: the MS2 matcher's model meets it (threshold 0.957, 135 values accepted, bound 4.6%), but the current model, trained on the current matcher's clusters, meets no threshold, so new upload runs send every value to review (PR #39; [The 5% promise](#the-5-promise)).
- Matching (Andrew's) runs in three stages that can be rerun one at a time (block, score, cluster), measures the country and industry weights from records with identical names instead of letting EM learn them, links at 0.001, and keeps each cluster to one record per source: the share of true validation pairs that end up in the same cluster rose from 0.806 to 0.872, and fusion's accuracy on its clusters from 0.777 to 0.819 ([matching README](containers/matching/README.md#performance-companies-base-validation), [evidence](docs/evidence/ms3-matching-one-per-source/README.md)). Each stage logs how many labelled validation pairs it kept, a check it never learns from.
- Ingestion takes its folders as arguments and asks Gemini only about sources the saved mapping does not cover; matching borrows a trained model for a pair of sources too small to train on ([evidence](docs/evidence/ms3-matching-fallback/README.md)); fusion reads every source in the normalized folder and records an added source in `run.json`.

## Milestone 2 deliverables

TrustMerge works on tables, not text or images, so the course's track for vision and other modalities applies: an ingestion and preprocessing pipeline and a baseline model, with no RAG pipeline. Each deliverable on the [Milestone 2 page](https://harvard-iacs.github.io/2026-AC215/milestone2/) and where to find it:

| Deliverable | Where |
|---|---|
| Screenshot of running instances | [running-containers.png](docs/screenshots/running-containers.png): terminal screenshot of a successful `just run pipeline` with the earlier launcher on 10/20, showing ingestion, matching, and fusion exiting 0, the healthy API, and the running web server. The earlier run's [Compose status](docs/evidence/ms2-docker/logs/compose-ps.txt) records the same successful stage states |
| Dockerfiles and build instructions | A `Dockerfile` in each of the six `containers/<name>/`. `scripts/pipeline.sh run` builds the five pipeline and app images; `scripts/pipeline.sh eval` builds evaluation. To build them all at once: `docker compose --profile pipeline --profile matching --profile eval build` |
| `pyproject.toml` with uv for each container | `containers/ingestion`, `containers/matching`, `containers/fusion`, `containers/evaluation`, and `containers/api`, each with a `uv.lock`. The frontend is TypeScript (`package.json` and `package-lock.json`, installed with `npm ci`) |
| `docker-compose.yml` and scripts | [docker-compose.yml](docker-compose.yml), with the batch stages in the `pipeline` profile (matching in `matching`, evaluation in `eval`), and the [scripts](scripts/) |
| Pipeline that runs with one command | `scripts/pipeline.sh run`: ingestion, matching, fusion, then the API and the review app. Select the new run in the app |
| Pipeline documentation and exact run instructions | [Architecture and data flow](#architecture-and-data-flow) and [Run the whole pipeline](#run-the-whole-pipeline) |
| Evidence that it works end to end | [Verified Docker run and evaluation](#verified-docker-run-and-evaluation): ingestion, matching, fusion, the API, and the app, with stage logs and matching/fusion evaluation results. [docs/evidence/ms2-run](docs/evidence/ms2-run/README.md) preserves the earlier gold-cluster runs and failure check; [trace-qualcomm.md](docs/evidence/ms2-run/trace-qualcomm.md) follows one company from its raw source rows to the API |
| Data versioning | Git for the inputs and normalized tables, DVC for the runs ([Data versioning](#data-versioning)). Ingestion and fusion each write a `manifest.json` with the code version, the MaDI-Bench commit, and the sha256 of the normalized tables |
| Ingestion and preprocessing pipeline | [containers/ingestion](containers/ingestion/README.md): schema matching with Gemini (cached in Git) and PyDI normalization |
| Baseline model, with datasets, hyperparameters, and versions | [containers/matching](containers/matching/README.md): an unsupervised Splink matcher, one model per pair of sources, with its blocking, comparison levels, and cutoff documented and each trained model saved in `data/matching/models/`. [containers/fusion](containers/fusion/README.md): rule-based fusion that picks one rule per attribute on the validation split. The chosen rules are in [tuned_rules.json](docs/evidence/ms2-run/results/tuned_rules.json); the parameters (tolerance, bootstrap samples, seed) and the code and data versions are in each run's [manifest.json](docs/evidence/ms2-run/results/manifest.json) |
| Experiment logs, early results, and the next iteration | [Early results and next steps](#early-results-and-next-steps), the [results of the evidence run](docs/evidence/ms2-run/README.md#results), and the [fusion error analysis notebook](notebooks/fusion_error_analysis.ipynb) |
| App mock-up and a working skeleton with UI and backend | Mock-up: its three boards as images ([upload](containers/frontend/design/mockup-1-upload.png), [review](containers/frontend/design/mockup-2-review.png), [export](containers/frontend/design/mockup-3-export.png)), the interactive [design/TrustMerge.html](containers/frontend/design/TrustMerge.html) (download and open it in a browser), and the [changes since MS1](containers/frontend/README.md#changes-since-the-ms1-mock-up). App: the React review app calling the FastAPI API ([Application screenshots](#application-screenshots)) |

## Repository layout

| Path | Content |
|---|---|
| `scripts/` | Bash scripts for running the app and the pipeline, the checks, API type generation, DVC data, P1 imports, and the Cloud Run deployment (`-h` shows a script's commands) |
| `containers/ingestion` | Schema matching, PyDI normalization, and one cleaned CSV per source; ingestion and normalization share this one container ([README](containers/ingestion/README.md)) |
| `containers/fusion` | Fusion baselines, per-value confidence, accept/review decisions, thresholds, and error analysis; the calibrated confidence model (`fusion-features`, `fusion-train`) and its prediction service (`fusion-serve`) ([README](containers/fusion/README.md)) |
| `containers/evaluation` | The grader: scores fusion runs and matching output against the MaDI-Bench gold with the benchmark's own scorer ([README](containers/evaluation/README.md)) |
| `containers/matching` | Entity matching: a Splink model per pair of sources, then clusters of records of the same company ([README](containers/matching/README.md)) |
| `containers/ml-workflow` | Kubeflow pipelines that run the containers above on Agent Platform (Vertex AI): the training pipeline and the upload pipeline ([README](containers/ml-workflow/README.md)) |
| `containers/api` | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | React review app ([README](containers/frontend/README.md)) |
| `containers/worker` | Runs ingestion, matching and fusion for a submitted job. [Worker guide](containers/worker/README.md) |
| `containers/mcp` | Claude Desktop tools for company updates and the company-card widget ([README](containers/mcp/README.md)) |
| `infra/cloud-run/` | Pulumi programs for the [state bucket](infra/cloud-run/state/README.md), [demo data](infra/cloud-run/demo-data/README.md), [on-demand public jobs](infra/cloud-run/public-jobs/README.md) and [GitHub release identity](infra/cloud-run/release/README.md). The earlier always-on design has its own [Redis and Filestore foundation](infra/cloud-run/foundation/README.md) and [private workloads](infra/cloud-run/workloads/README.md). |
| `data/raw/madi/` | Committed MaDI-Bench inputs at the team-pinned revision ([provenance](data/raw/madi/SOURCE.md)) |
| `data/normalized/` | Committed source CSVs and the cached schema mapping |
| `data/matching/` | Matching output: `candidates.parquet`, `pairs.csv`, `membership.csv`, `metrics.json`, the stage reports `block.json` and `score.json`, the trained models, and a manifest; ignored by Git and versioned with DVC (`data/matching.dvc`) |
| `data/eval/` | Evaluation results, one JSON file per graded run or membership; ignored by Git |
| `data/runs/<run_id>/` | Runs read by the API: fusion runs from `scripts/pipeline.sh run` and imported runs such as `p1_stored`; versioned with DVC through `data/runs.dvc` ([Data versioning](#data-versioning)) |
| `data/reviews/<run_id>.jsonl` | Append-only reviewer decision logs, in the team's review format; ignored by Git |
| `data/logs/<run_id>/` | Historical stage logs and timings from the earlier launcher; ignored by Git. Current `scripts/pipeline.sh run` streams stage logs to the terminal |
| `docs/` | [Design document](docs/design.md), [testing](docs/testing.md), [MS4 presentation outline](docs/ms4-presentation.md), [Project plan](docs/plan.md), [decision log](docs/decisions.md), [team guide](docs/team_guide.md) ([PDF](docs/TrustMerge_Team_Guide.pdf)), [shared file formats](docs/shared_formats/), [evidence of the MS2 pipeline run](docs/evidence/ms2-run/README.md), the MS3 evidence ([W&B](docs/evidence/ms3-wandb), [Cloud Run](docs/evidence/ms3-cloud-run), [pipelines](docs/evidence/ms3-pipelines/README.md), [matching fallback](docs/evidence/ms3-matching-fallback/README.md)), and [Claude PR reviewer](docs/pr-reviewer.md) |
| `notebooks/` | [Fusion error analysis](notebooks/fusion_error_analysis.ipynb) |
| `AGENTS.md` | Repository instructions for coding agents, including the required PR review loop |
| `CLAUDE.md`, `GEMINI.md` | Import the shared instructions from `AGENTS.md` for Claude Code and Gemini CLI |

## Architecture and data flow

The diagrams show the batch pipeline and the review app that share the local `data/` folder. In Compose, the API can also queue a job in Redis for a worker. The public job service starts a Cloud Run Job on demand and stores results in Cloud Storage. [Design document](docs/design.md) · [Public jobs architecture](infra/cloud-run/public-jobs/README.md)

In both diagrams, boxes are Docker containers, cylinders are folders, the rounded box is Google's Gemini service, and the circle is the reviewer. Arrows point the way data moves. The dotted arrow is a one-time call.

### Pipeline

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

- `scripts/pipeline.sh run` runs ingestion, matching, and fusion in order, then starts the review app ([Run the whole pipeline](#run-the-whole-pipeline)). They also run one at a time: `scripts/pipeline.sh ingest`, `scripts/pipeline.sh match`, and `scripts/pipeline.sh fusion`, which uses the gold clusters by default (see Fusion below).
- The MaDI-Bench copy holds the benchmark's source tables, target schema, taxonomies, and gold labels. It is an unchanged copy pinned to one upstream revision and committed in `data/raw/madi/` ([provenance](data/raw/madi/SOURCE.md)), so nothing is fetched at run time.
- Ingestion maps each source's columns to the target schema and normalizes the values with PyDI, so there is no separate preprocessing container. The mapping was proposed once by Gemini and is committed as `data/normalized/schema_mapping.csv`, so `scripts/pipeline.sh run` and `scripts/pipeline.sh ingest` never call Gemini and pass no credentials. Only the ingestion dev shell, with a GCP key, calls Gemini, and only when that file is missing ([ingestion README](containers/ingestion/README.md)).
- Matching writes its clusters to `data/matching/` ([matching README](containers/matching/README.md)).
- Fusion picks one rule per attribute on the validation split using the gold labels, gives each value a confidence from source agreement, and scores the run on its own split. That is validation by default, so the score is in-sample; a test-split run reuses a validation run's rules and is run once (`--split test --final --from-run`, [fusion README](containers/fusion/README.md)). It also reads the GICS taxonomy to map industries, and the raw source tables to tell normalization errors from values that no source gets right. `scripts/pipeline.sh fusion` reads the benchmark's gold clusters in place of matching's: an oracle that measures fusion alone.
- The P1 importer turns the stored output of P1, MaDI-Bench's human-designed PyDI pipeline, into the run `p1_stored`. It runs on the API image and reads that output from a separate sparse clone of the MaDI-Bench repository ([Import the stored P1 fusion run](#import-the-stored-p1-fusion-run)).
- Evaluation grades a run with the benchmark's own scorer and writes the result to `data/eval/` without changing the run. It can also grade matching's clusters on their own, straight from `data/matching/` (`scripts/pipeline.sh eval matching --membership /data/matching/membership.csv`; [evaluation README](containers/evaluation/README.md)).

### Review app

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

`scripts/app.sh up` starts the web server and the API with Docker Compose (services `frontend` and `api`), plus the job queue and a worker (services `redis` and `worker`, which this diagram leaves out: the [design document](docs/design.md#4-data-flow-diagram) shows the job path), and publishes the web server and the API only on 127.0.0.1, at ports 3000 and 9000 by default, because the API has no authentication ([Run the application](#run-the-application)). nginx serves the built React app and forwards its `/api/` calls to the API. The API never changes a run, by design rather than through a read-only mount (Compose mounts `data/` writable). It computes each value's confidence from source agreement, or takes a candidate `score` column when a run has one, and appends each reviewer decision to `data/reviews/<run_id>.jsonl`. Exports apply those decisions without rewriting the run; the decision-log download is the raw log, including superseded and stale decisions. The API also serves `p1_sample`, a 39-company sample run built into its image, so the app works from a clean clone. On Cloud Run the same image forwards `/api/` to the deployed API ([The review app](#the-review-app)). Uploading a CSV on the Sources screen only previews its columns and a suggested mapping; it does not start ingestion. The run-folder contract and the scoring rules are in the [API README](containers/api/README.md).

## Application screenshots

These captures show the current app with the bundled 39-company `p1_sample`, an auto-accept threshold of **0.75**, and no saved review decisions.

### Inspect sources

The first step, **Sources**, shows loaded-source counts, reference column mappings, and target-schema coverage. **Preview another source (CSV)** shows how an extra CSV's columns would map to the schema; it does not add the source to the run or start the pipeline. The selected run is then opened for review. Loaded-source mappings are reference metadata from the bundled MaDI inputs; uploaded-file previews come from the API.

![Sources screen showing the three loaded sources, reference column mappings, and target-schema coverage](docs/screenshots/sources.png)

### Review uncertain values

Compare candidate values, source evidence, and confidence before accepting a value, editing it, or marking it unresolved. The queue below includes a conflicting Air Canada record. A cell that no source gives a value for is counted as **No source value** (the API's `unresolved` status). Single-key keyboard shortcuts are off until you tick **Use keyboard shortcuts**, because every decision is saved at once to the shared log and cannot be undone in the app.

![Review screen showing status counts, the confidence threshold with its hint, the Air Canada review case, candidate values, and decision controls](docs/screenshots/review.png)

### Export with provenance

Inspect consolidated records and the selected value's provenance, then download the CSV and reviewer decision log. The records table scrolls within the page, so the capture shows part of the 39-company result. Strings such as `New JerseyTrenton, New Jersey` are preserved from the [bundled P1 output](containers/api/sample_data/runs/p1_sample/fused.csv).

![Export screen showing consolidated records, status highlights, selected-value provenance, and CSV and JSONL downloads](docs/screenshots/export.png)

To refresh the screenshots, follow the [local API instructions](containers/api/README.md#local-api-without-docker), replacing `TM_REVIEWS_DIR=../../data/reviews` in the startup command with `TM_REVIEWS_DIR="$(mktemp -d)"` to use an empty temporary directory. In another terminal, run `npm install && npm run dev` in `containers/frontend` and open http://localhost:5173. Select `p1_sample` and set the threshold to `0.75`. Capture each screen at a 1440 px viewport width after it loads, without saving review decisions. Keep the images in `docs/screenshots/` in sync with the UI.

## Run the application

Requires Docker with Compose 2.20.0 or newer (the optional dependency in `docker-compose.yml` uses `required`, [added in 2.20.0](https://docs.docker.com/reference/compose-file/services/#long-syntax-1); tested with v5.0.2) and Bash. The project's commands are Bash scripts in [scripts/](scripts/); they need only Docker, plus Git for the pipeline and uv for `scripts/data.sh`. Run them from the repository root, or by their path from any folder. `-h` shows a script's commands:

```bash
scripts/app.sh up         # build and start the API on :9000, the review app on :3000, Redis and a worker
scripts/app.sh logs       # follow logs
scripts/app.sh workers 2  # run two workers (each matching run needs about 8 GiB)
scripts/app.sh down       # stop
```

Open http://localhost:3000 for the app and http://localhost:9000/docs for the API. A 39-entity sample of the MaDI-Bench P1 output ships with the API, so the app works from a clean clone. `scripts/app.sh up` starts the API, the frontend, the job queue (Redis) and one worker; `scripts/pipeline.sh run` runs the pipeline first ([Run the whole pipeline](#run-the-whole-pipeline)). The MS4 summary of how to run, scale and test the app is in [Milestone 4 deliverables](#run-the-app).

## Call the API

The API is a FastAPI service. With the app running (`scripts/app.sh up`), its base URL is http://localhost:9000, its interactive documentation is at http://localhost:9000/docs, and its OpenAPI schema is at http://localhost:9000/openapi.json. The [API README](containers/api/README.md#endpoints) lists every endpoint and its parameters. Requests and responses are JSON, except the CSV upload and the two downloads (CSV and JSON Lines). The endpoints that sort values into auto-accepted, needs review, and unresolved take an optional `threshold` between 0 and 1. Without it, each run uses its own default: the threshold fusion's decisions used, recorded in the run's `run.json` (0.957 for the calibrated run). `null` there means no threshold met fusion's tolerance, so nothing is accepted (shown as 1.0), as in upload runs made with the current model. Runs that record no threshold use 0.75. `GET /api/runs` lists each run's default.

The examples use `p1_sample`, the 39-company sample run that ships with the API, so they work from a clean clone. The responses below were recorded on 2 November and are shortened where marked. They call the local API, which needs no key. The deployed API needs one ([the same calls on the deployed API](#call-the-deployed-api)).

```bash
curl -s localhost:9000/api/health
# {"status":"ok","version":"0.1.0","runs":1}      runs counts the runs found, 1 on a clean clone

curl -s localhost:9000/api/runs                 # the runs found, with their entity and value counts
curl -s localhost:9000/api/runs/p1_sample       # counts per status and attribute, sources, benchmark scores
```

The model's predictions are the fused values with their confidence. They are made in batch: `fusion-run --method calibrated` scores every candidate value with the trained model and writes the result as a run, and the API serves it with `confidence_source: "model"` (the calibrated run on the deployed API, [below](#call-the-deployed-api)). The same model also sits behind an online prediction service, `fusion-serve` (`POST /predict`, `fusion_engine.serve`), which is tested (`containers/fusion/tests/integration/test_serve.py`) but not deployed ([fusion README](containers/fusion/README.md#prediction-service-ms3)). `p1_sample`, used in these examples, has no model: its confidence is the share of sources that agree. The review queue returns the values below the threshold, least confident first:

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

`action` is `accept`, `edit`, or `unresolved`. Accept takes the fused value or a value some source gives (for a broad industry label that fusion maps to a GICS industry, the mapped name; the label itself needs `edit`); any other value needs `edit`, and the API answers 422 otherwise. The consolidated records and the decision log download as files:

```bash
curl -s -o p1_sample.csv localhost:9000/api/runs/p1_sample/export.csv   # status, confidence, and sources per value
curl -s localhost:9000/api/runs/p1_sample/decisions.jsonl               # the decision log
```

## Train the confidence model

A logistic regression predicts, for each candidate value, the probability that it is correct; the tuned rules still pick the value, and the model gives its confidence. Train it on a validation run of the clusters it will be used on (matching's clusters for the app). From the repo root, with Docker running, first get a validation run to train on, in one of two ways:

- `scripts/data.sh pull` restores the team's runs from DVC, including `20261026-2241_tuned_validation_pipeline` (the MS2 matcher's clusters). It needs the team's key ([Data versioning](#data-versioning)).
- `scripts/pipeline.sh run` makes a new run on this machine and needs no credentials: ingestion, matching, and fusion on matching's clusters, then it starts the app ([Run the whole pipeline](#run-the-whole-pipeline)). Fusion prints the run's ID (`run_id=`), and the run is in `data/runs/<run_id>/`. On the current matcher's clusters the model meets no 5% threshold ([The 5% promise](#the-5-promise)).

Then train on it. `--wandb` logs to W&B and needs the key set up first ([W&B setup](#wb-setup)); without a key, drop `--wandb` and nothing goes online:

```bash
RUN=/data/runs/<validation run>    # e.g. /data/runs/20261026-2241_tuned_validation_pipeline
containers/fusion/docker-shell.sh fusion-features --run $RUN            # features.csv, labels from the gold
containers/fusion/docker-shell.sh fusion-train --run $RUN --wandb       # $RUN/model/, logged to W&B
containers/fusion/docker-shell.sh fusion-run --method calibrated --model $RUN/model --split validation --clusters pipeline
```

The calibrated run's `run.json` records the model's frozen threshold (and `model_version`), and the app and the API use it as that run's default auto-accept threshold, so their counts match fusion's own decisions.

Every candidate is scored out-of-fold (5 folds split by company), so no company is scored by a model that saw it. The other choices were made on the same data: the tuned rules and the 5% threshold were both selected on these 100 validation companies, so the numbers below are validation results. The test split is run once, with rules, model and threshold frozen, in MS5. On matching's clusters (validation split, MaDI-Bench fusion gold v2, 614 graded values), MS2's agreement confidence cannot auto-accept anything at a 5% error bound (one-sided 95% upper bound); Niloofar's model (trained on the validation run `20261026-2205_tuned_validation_pipeline`, the one in the W&B screenshots below) accepts 155 values with 3 wrong (bound 4.9%), at the same accuracy (0.783, tuned rules), with calibration error (ECE) 0.038.

The model folder of that run was not shared, so the model recorded in DVC and served by the API was retrained with the same code on the validation run `20261026-2241_tuned_validation_pipeline` (the same 614 graded values): at a 5% error bound it accepts 135 values with 2 wrong (bound 4.6%), at accuracy 0.777, with ECE 0.029 (the cloud run `train-20261110-0242` gives the same numbers). Its folder is `data/runs/20261026-2241_tuned_validation_pipeline/model/` (DVC) and `gs://trustmerge-models/20261026-2241_tuned_validation_pipeline__logreg/`.

### The 5% promise

A value is auto-accepted only while we are 95% sure that at most 5% of the accepted values are wrong: the one-sided 95% upper bound on their error must stay at or under 5%. The work is to raise how many values are accepted under that limit, and the limit stays at 5% when a model misses it.

| Model, trained on the clusters of | Accepted | Wrong | Upper bound on the error | Meets 5% |
|---|---|---|---|---|
| The MS2 matcher (`20261026-2241_tuned_validation_pipeline`, cloud run `train-20261110-0242`; used by the demo run below) | 135 | 2 (1.5%) | 4.6% | Yes, threshold 0.957 |
| The current matcher, one record per source (`train-20261111-051511`, W&B `m41d6019`; used by the upload pipeline) | 108 at its best | 2 (1.9%) | 5.7% | Not yet |
| MS5: the matcher after PR #92 (`20261213-1910_tuned_validation_pipeline__logreg`, W&B `bs6wwpse`; passed `fusion-gate`) | 180 at its best | 6 (3.3%) | 6.5% | Not yet; on the test split it accepts nothing |

- The current model's two wrong values among its 108 most confident are values every source agrees on and the benchmark's answer differs from (Steinhoff International's country, Dish Network's revenue), so better matching can't remove them; only a model that scores them lower can.
- It would take 124 accepted values with only 2 wrong among them to bring the bound under 5%. More labelled validation companies, or fewer wrong values near the top, is the way there, not a looser limit.
- The bound treats the accepted values (135 or 108) as independent draws, but values cluster within the 100 companies. Here the two wrong values are in different companies, and a bootstrap that resamples whole companies gives a lower 95th percentile: 3.3% for the MS2 model (`train-20261110-0242`) at 135 accepted and 4.1% for the current model (`train-20261111-051511`) at 108 (fusion's `bootstrap_ratio(cells, accepted & ~correct, accepted, n_boot=10000, level=0.90)` on each model's 614 out-of-fold cells, `oof_cells.csv` in its model folder). With only two errors that bootstrap is less reliable than the exact bound, so the exact bound stays the measure.
- The threshold is the best of many on the same validation companies, which makes its bound optimistic: the MS2 model's 0.957 sits just above a wrong value, and one step lower (136 accepted, 3 wrong) the bound is 5.6%. So even a bound under 5% is a validation result. The MS5 test-split run, with the rules, the model and the threshold fixed, is the check of the promise.
- Until a model meets 5% on the current clusters, runs on them (new upload runs, made with the model of `train-20261111-051511`) accept nothing, and every value goes to review. The deployed upload run `upload-20261110-024317-0d48` predates the retrain and still uses threshold 0.957, so it does accept values.

![Upper bound on the error of auto-accepted values against how many are accepted, for the MS2 model and the current model, with the 5% promise as a line](docs/evidence/ms3-accuracy-coverage/accuracy_coverage.png)

For information only, the current model (`train-20261111-051511`) would accept 224 values if the bound could reach 8% (11 wrong), and 242 at 10% (16 wrong). Those are looser tolerances read off the curve after the fact, not targets ([evidence and the script that draws the figure](docs/evidence/ms3-accuracy-coverage/README.md)).

**Demo.** To show both outcomes, accepted values and values sent to review, use the calibrated run `20261109-2214_calibrated_validation_pipeline`: the MS2 matcher's clusters with the model that meets 5% (threshold 0.957). The deployed API serves it ([Deploy the API to Cloud Run](#deploy-the-api-to-cloud-run)), and the app opens the newest team run, which after `scripts/data.sh pull` is this one (upload runs are never the default). Its model was trained on these same companies, so its accepted values are in-sample: the demo shows how accepting and reviewing look, not evidence of the promise. The app shows 2,819 of its 89,328 values auto-accepted (at threshold 0.957) because the run fuses all 11,166 entities; only the 614 values of the 100 validation companies have gold answers, so only they are graded.

### W&B setup

Put three lines in the repo's `.env` (git-ignored); the fusion `docker-shell.sh` passes only these, and `OPENROUTER_API_KEY` for Jev trials, into the container, by name:

```
WANDB_API_KEY=<your key>
WANDB_ENTITY=niloofar_karimi-harvard-university
WANDB_PROJECT=trustmerge
```

Runs: [trustmerge project](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge) (W&B is now hosted by CoreWeave Forge). The project is private to the team, so its links need a sign-in; the screenshots show the runs: [`m41d6019`, the current model's](docs/evidence/ms3-pipelines/training-wandb.png), and the ones below. The teaching staff can be added to the project on request. Without `--wandb`, nothing goes online; tests use offline mode.

![W&B workspace: seven training runs, local and on Vertex AI, with model weights and reliability diagram](docs/evidence/ms3-wandb/wandb-workspace-all-runs.png)

More screenshots: [earlier workspace with the first three local runs](docs/evidence/ms3-wandb/wandb-workspace.png), [main run charts](docs/evidence/ms3-wandb/wandb-main-run-charts.png), [weights table](docs/evidence/ms3-wandb/wandb-main-run-weights.png), [reliability table](docs/evidence/ms3-wandb/wandb-main-run-reliability.png).

## Deploy the API to Cloud Run

Production releases run automatically after a tested merge to `main`. Pulumi saves production state in the private, versioned bucket `gs://trustmerge-pulumi-state-587577989771`. The release identity and public job service each have their own checkpoint. The MCP service runs in private staging. [Find the production stacks](infra/cloud-run/release/README.md#find-the-production-stacks) · [MCP staging guide](containers/mcp/README.md#private-cloud-run-staging)

For a manual deploy of one service, operators can run `scripts/deploy.sh api` for the review API or `scripts/deploy.sh app` for the review app. Both commands target project `trustmerge` in `us-central1`. They need only Docker. The script runs gcloud in Google's container image and mounts the team's service-account key read-only from `GOOGLE_APPLICATION_CREDENTIALS`. The deployed API runs as `tm-run` and reads its API key from Secret Manager. [API key](#api-key) · [Credentials and secrets](#credentials-and-secrets)

The service is live at <https://trustmerge-api-587577989771.us-central1.run.app> (interactive docs at [`/docs`](https://trustmerge-api-587577989771.us-central1.run.app/docs)). It serves the bundled `p1_sample` run, the pipeline run `20261026-2241_tuned_validation_pipeline` (agreement confidence), `20261109-2214_calibrated_validation_pipeline`, the same clusters with the MS3 model's calibrated confidence, and `upload-20261110-024317-0d48`, the first run of the [upload pipeline](#the-upload-pipeline) (the three benchmark sources plus a ten-company sample). The fifth run, `upload-20261116-224125-b3e5`, is also served from the Cloud Storage runs bucket. It is absent from the current `data/runs.dvc` manifest. The calibrated run and the first upload record the model's auto-accept threshold, 0.957, which the API uses as their default ([Train the confidence model](#train-the-confidence-model)); the first upload run was made before the model was retrained. The calibrated run is the demo run: its model meets the 5% promise, so both accepted values and values for review show ([The 5% promise](#the-5-promise)). Its first request after an idle period waits while an instance starts: a cold first call took 7.7 s for `/api/health` and 11.6 s for `/api/runs`.

![Terminal on 12 November: curl through the review app with no key (/api/health, then one auto-accepted value of the calibrated run with -i), and a direct call to the API without the key, HTTP 401](docs/evidence/ms3-cloud-run/curl-app.png)

*The current capture, 12 November, in a terminal. The commands: `/api/health` and one auto-accepted value of the calibrated run (`curl -si`), both through the review app's `/api/` path, where nginx adds the key, so they send none; then a direct call to the API's `/api/runs` without the key, which prints `HTTP 401`. The screenshot shows the response headers `date`, `server: Google Frontend` and `content-length: 892`, and the start of the JSON body: `"total":2819`, `"confidence_source":"model"`, `"auto_status":"auto_accepted"` (Eastman Chemical, `founded` 1920-01-01), cut at the terminal's width. The health reply and the status and `x-request-id` header lines did not render in it; [`curl-through-app.txt`](docs/evidence/ms3-cloud-run/curl-through-app.txt) has the full output of the same two app calls, from a capture five minutes earlier, with their command lines.*

![curl calls to the deployed API (before the API key): /api/health, then one cell of the pipeline run with its X-Request-ID header](docs/evidence/ms3-cloud-run/curl.png)

*The earlier capture, `curl.png`, was taken before the API key was added: `/api/health` still answers like that, but the other calls now send the header `X-API-Key` ([API key](#api-key)).*

**One-time project setup.** This is done for the project `trustmerge`; a new project needs it once. A project owner runs these, for example in [Cloud Shell](https://shell.cloud.google.com), which comes signed in with gcloud. They turn on the services, create the image repository, the runs bucket, and the API's service account, let that account read the bucket, and give the team's account what deploying and uploading runs need. The API's key (a Secret Manager secret) is created by `scripts/owner-setup.sh` ([API key](#api-key)), which `deploy.sh api` and `app` need before they build:

```bash
PROJECT=trustmerge REGION=us-central1
DEPLOYER=trustmerge-service-account@$PROJECT.iam.gserviceaccount.com
RUNTIME=tm-run@$PROJECT.iam.gserviceaccount.com
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com artifactregistry.googleapis.com logging.googleapis.com
gcloud artifacts repositories create trustmerge --repository-format=docker --location=$REGION
gcloud storage buckets create gs://trustmerge-data --location=$REGION --uniform-bucket-level-access
gcloud iam service-accounts create tm-run --display-name="TrustMerge API on Cloud Run"
gcloud storage buckets add-iam-policy-binding gs://trustmerge-data --member=serviceAccount:$RUNTIME --role=roles/storage.objectViewer
gcloud storage buckets add-iam-policy-binding gs://trustmerge-data --member=serviceAccount:$DEPLOYER --role=roles/storage.objectAdmin
for role in roles/run.admin roles/artifactregistry.writer roles/logging.viewer; do
  gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$DEPLOYER --role=$role --condition=None
done
gcloud iam service-accounts add-iam-policy-binding $RUNTIME --member=serviceAccount:$DEPLOYER --role=roles/iam.serviceAccountUser
```

**Deploy and redeploy.** From the repo root, with Docker running:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=/path/to/trustmerge-key.json   # outside the repo
scripts/deploy.sh upload-run <run_id>    # optional: copy a run's API files to gs://trustmerge-data/runs/<run_id>/
scripts/deploy.sh api                    # build for linux/amd64, push, deploy; keeps the service's access
scripts/deploy.sh smoke                  # /api/health without the key, /api/runs refused without it, /api/runs and /api/metrics with it
```

**First deploy, in order.** On a new project, run these in this order, and run deploys in the foreground: twice, `scripts/deploy.sh app` run as a background job hung at its first gcloud call.

1. The one-time `gcloud` block above (a project owner, in Cloud Shell).
2. `bash scripts/owner-setup.sh` (a project owner, in Cloud Shell): creates `tm-app`, the API key's secret and the roles the pipelines need ([owner setup](#once-owner-setup-and-the-wb-key)).
3. `scripts/deploy.sh api --public`
4. `scripts/deploy.sh smoke`
5. `scripts/deploy.sh app --public` ([The review app](#the-review-app))

Once the bucket exists (step 1), `scripts/deploy.sh upload-run <run_id>` copies the runs the API should serve besides the bundled `p1_sample`.

Running `scripts/deploy.sh api` again redeploys: the image is tagged with the commit (`-dirty` when `containers/api` has uncommitted changes), and Cloud Run sends all traffic to the new revision. The service mounts the bucket `trustmerge-data` read-only, so it serves the bundled `p1_sample` run and every run uploaded under `runs/`. Reviewer decisions go to `/tmp`, which on Cloud Run is held in the instance's memory: they are a demo and disappear when the instance stops. The service runs at most one instance, and none while idle.

**Cloud Run configuration.** What `scripts/deploy.sh` sets on the two services, in the project `trustmerge`, region `us-central1`. The images are in Artifact Registry, `us-central1-docker.pkg.dev/trustmerge/trustmerge`, tagged with the commit:

| Setting | API, `trustmerge-api` | Review app, `trustmerge-app` |
|---|---|---|
| Image | `api:<commit>` | `frontend:<commit>` |
| Port | 9000 | 80 |
| CPU, memory | 1 CPU, 1 GiB | 1 CPU, 512 MiB |
| Execution environment | gen2 | not set (Cloud Run's default) |
| Instances | minimum 0, maximum 1 | minimum 0, maximum 2 |
| Service account | `tm-run@trustmerge.iam.gserviceaccount.com` | `tm-app@trustmerge.iam.gserviceaccount.com` |
| Environment variables | `TM_LOG_FORMAT=json`, `TM_RUNS_DIR=/data/gcs/runs`, `TM_REVIEWS_DIR=/tmp/reviews`, `TM_REVIEW_LOG_MAX_BYTES=1000000` | `API_UPSTREAM=<the API's URL>` |
| Secret | `TM_API_KEY` from `trustmerge-api-key`, pinned to the version read at deploy time | `API_KEY` from the same secret and version |
| Volume | Cloud Storage bucket `trustmerge-data`, read-only, at `/data/gcs` | none |
| Access | public with `--public`; a later deploy keeps it | public with `--public`; a later deploy keeps it |

The request timeout and concurrency are not set, so Cloud Run's defaults apply. Deployed on 12 November: the API as revision `trustmerge-api-00005-8xt`, from commit `37af0eb`, and the app as revision `trustmerge-app-00001-ckv`, from the image `frontend:37af0eb9d819`.

**Access.** The team's service is public: anyone can reach it, and every call to its own address except `/api/health` and the docs needs the API key ([API key](#api-key)); callers without the key use the review app's `/api/` path ([Call the deployed API](#call-the-deployed-api)). A redeploy keeps the service's access as it is. `scripts/deploy.sh api --private` makes it private, and `api --public` makes it public again; a new service starts private. A private service needs the caller to have the `run.invoker` role and send an identity token (and the API key, as for a public one). `scripts/deploy.sh grant user:<email>` gives someone that role, and they call the service with:

```bash
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" -H "X-API-Key: $TM_API_KEY" <service URL>/api/runs
```

The API key is the only sign-in the API has, and it is one shared key: anyone who holds it can also record reviewer decisions on the demo instance, and the latest decision for a cell is whoever wrote last. Each run's decision log there is capped at 1 MB (`TM_REVIEW_LOG_MAX_BYTES`, thousands of decisions); once it is full, `POST /api/runs/{run_id}/decisions` answers 507 until the instance restarts. The cap bounds the memory the log takes and the time each request spends reading it.

### Credentials and secrets

What each credential is, what it can do, and who uses it. None is in the repository or in an image.

| Credential | What it can do | Where it is, and who uses it |
|---|---|---|
| The deploy key: the team's key file for `trustmerge-service-account@trustmerge.iam.gserviceaccount.com` | Deploy the Cloud Run services, push images, write the runs bucket, start pipeline runs, read the API key's secret, and act as `tm-run`, `tm-app` and `tm-train` | A file on a teammate's computer, outside the repo, named by `GOOGLE_APPLICATION_CREDENTIALS`. `scripts/deploy.sh` mounts it read-only into gcloud's container for the command and never prints it; it is never in an image. Not shared with the graders |
| `tm-run` | Reads the runs bucket (`trustmerge-data`) and the API key's secret | The API's identity on Cloud Run, with no key file |
| `tm-app` | Reads the API key's secret; no project or bucket roles | The review app's identity on Cloud Run, so the public app can't read the data bucket |
| `tm-train` | Runs the pipeline steps and the training job, reads and writes both buckets, pulls the images, writes logs, and reads the W&B secret and no other | The pipelines' identity on Agent Platform, with no key file |
| The W&B key (secret `wandb-api-key`) | Logs a training run to W&B | Niloofar adds it; the training job, as `tm-train`, reads it from Secret Manager when it starts. Locally it is in the git-ignored `.env` ([W&B setup](#wb-setup)). Never a pipeline parameter or part of an image |
| The API key (secret `trustmerge-api-key`) | Lets a caller use the API's own address (`X-API-Key`) | `scripts/owner-setup.sh` creates it. Cloud Run gives it to the API (`TM_API_KEY`) and to the app's nginx (`API_KEY`), and the deploy account reads it for `smoke` and `api-key`. Not shared with the graders ([API key](#api-key)) |

### API key

The deployed API refuses a call unless it carries the header `X-API-Key` with the right key: HTTP 401, `{"detail": "Missing or wrong API key (X-API-Key)."}` and a `WWW-Authenticate: APIKey` header. Three kinds of request need no key: `GET /api/health` (Cloud Run's checks and `deploy.sh` use it), the interactive docs (`/docs`, `/redoc`, `/openapi.json`; **Authorize** in `/docs` takes the key), and a browser's CORS preflight (`OPTIONS`). The key is one random value in the Secret Manager secret `trustmerge-api-key`. Cloud Run gives it to the API as the environment variable `TM_API_KEY` and to the review app's nginx as `API_KEY` (`--set-secrets`, from `scripts/deploy.sh`, which pins the secret version that is the latest when the deploy starts: `TM_API_KEY=trustmerge-api-key:<version>`, not `latest`). Only the app's nginx and the team's own checks (`deploy.sh smoke` and `api-key`) use the key; it is not shared with the graders. With `TM_API_KEY` unset, which is the case under Docker Compose and in the tests, the API checks nothing. The check runs before routing and is logged like any other 4xx (status 401, `WARNING`, route `unauthorized`); neither the key nor what a caller sent is ever logged or returned.

`scripts/owner-setup.sh` (run by a project owner in Cloud Shell, [owner setup](#once-owner-setup-and-the-wb-key)) creates the secret with a random value that it never prints, and lets the API's account `tm-run`, the app's account `tm-app` and the team's deploy account read it. The deploy account also gets the viewer role on this one secret, because `deploy.sh` reads the secret's latest version number with `gcloud secrets versions describe` before it builds (which also stops it when the secret is missing), and the accessor role does not allow that. `scripts/deploy.sh api` and `app` stop with that instruction when the secret is missing. `deploy.sh smoke` shows that the key is enforced: `/api/health` answers without it, `/api/runs` answers 401 without it (the API's own message, not Cloud Run's), and `/api/runs` and `/api/metrics` answer 200 with the secret's latest key.

**Getting the key.** Teammates read it with the deploy account's key file, the same way as for every other `deploy.sh` command:

```bash
export TM_API_KEY="$(scripts/deploy.sh api-key)"   # the key goes into the variable, not to the screen: keep it out of chat, commits and screenshots
```

(The raw command is `gcloud secrets versions access latest --secret=trustmerge-api-key --project=trustmerge`, for an account that has been granted the secret.) The key is for the team's own direct calls to the API. It is not posted with the submission or given to the teaching staff: they use the review app, or call the API through the app's address, where nginx adds the key ([Call the deployed API](#call-the-deployed-api)). The key protects the API's own URL; it is not a user sign-in, and the review app (public) calls the API with it for every visitor, so share the app's address, not the key, to share the demo.

**Rotating the key.** A project owner adds a new secret version in Cloud Shell, then the team deploys the API and the app again. Each deploy reads the secret's latest version number once and gives Cloud Run that number (`--set-secrets TM_API_KEY=trustmerge-api-key:<version>`), not `latest`: Cloud Run resolves an environment-variable secret when an instance starts, so with `latest` a cold start after a rotation would take the new key while a warm instance kept the old one, and the two services could disagree (Cloud Run's [documentation](https://docs.cloud.google.com/run/docs/configuring/services/secrets) recommends pinning a version for that reason). A service keeps the version it was deployed with until it is deployed again, so adding a version breaks nothing by itself, and a deploy with a new version always makes a new revision. Because the key is shared by the two services, the app's calls get 401 between the API's deploy and the app's, for several minutes (each deploy builds and pushes an image first):

```bash
# Cloud Shell, as a project owner: a new random value, never shown
head -c 32 /dev/urandom | base64 | tr -d '\n/+=' | gcloud secrets versions add trustmerge-api-key --project=trustmerge --data-file=-
scripts/deploy.sh api      # then the app, so both hold the same version
scripts/deploy.sh app
scripts/deploy.sh smoke    # reads the latest version and calls the API with it; the key calls get 401 while the API runs an older one
```

A secret version made by hand must not end in a newline (use `printf %s`, not `echo`): the API strips it, but nginx would send it as part of the header value.

### Call the deployed API

Graders, and anyone without the key, call the API through the review app: its `/api/` path goes to the API and nginx adds the key, so no header is needed. The calls in [Call the API](#call-the-api) work this way with the app's address:

```bash
APP=https://trustmerge-app-587577989771.us-central1.run.app
curl -s $APP/api/health
curl -s $APP/api/runs
curl -s "$APP/api/runs/p1_sample/cells?status=needs_review&limit=1"
curl -s "$APP/api/runs/20261109-2214_calibrated_validation_pipeline/cells?status=auto_accepted&limit=1"   # a model-scored value
curl -s -X POST $APP/api/runs/p1_sample/decisions -H 'Content-Type: application/json' \
  -d '{"cell_id": "4bc660e7b4.name", "action": "accept", "reviewer": "demo"}'
```

The app limits the calls it forwards ([The review app](#the-review-app)). The API's interactive docs are at its own address, [`/docs`](https://trustmerge-api-587577989771.us-central1.run.app/docs), and open without a key. Reading them works, but **Try it out** there sends no key and gets 401 (**Authorize** takes the key, which graders don't have), so graders try calls through the app's `/api/` path above. The calibrated run's cell shows `"confidence_source": "model"`; `p1_sample`'s cells show agreement confidence.

The team's own direct calls to the API's address need the key header:

```bash
URL=https://trustmerge-api-587577989771.us-central1.run.app
curl -s $URL/api/health                                    # no key needed
curl -s -H "X-API-Key: $TM_API_KEY" $URL/api/runs          # without the header: HTTP 401
curl -s -H "X-API-Key: $TM_API_KEY" "$URL/api/runs/p1_sample/cells?status=needs_review&limit=1"
curl -s -X POST $URL/api/runs/p1_sample/decisions -H "X-API-Key: $TM_API_KEY" \
  -H 'Content-Type: application/json' -d '{"cell_id": "4bc660e7b4.name", "action": "accept", "reviewer": "demo"}'
```

### The review app

The review app runs on Cloud Run as its own service, `trustmerge-app`, next to the API, at <https://trustmerge-app-587577989771.us-central1.run.app>. It is the image Docker Compose runs: nginx serves the built React app and forwards every `/api/` call to the API's URL, adding the API key, so the browser talks to one origin and never holds the key.

![The deployed review app, review screen of the calibrated run: 2,819 auto-accepted, 54,312 needs review, 32,197 unresolved at threshold 0.957, and the first case in the queue](docs/evidence/ms3-cloud-run/app-deployed.png)

*The deployed app on 12 November, on the review screen of the calibrated run `20261109-2214_calibrated_validation_pipeline` (the app's default run), at its threshold of 0.957. No decision was saved.*

```bash
scripts/deploy.sh app --public    # build for linux/amd64, push, deploy; then fetch /, /api/health and /api/runs from the app
scripts/deploy.sh url app         # print the app's URL (`url` alone prints the API's)
```

A new service starts private, so the first deploy needs `--public`; after that `scripts/deploy.sh app` keeps the app's access, as `api` does. With `--public`, the closing checks must succeed without credentials, so the script fails when a visitor without a Google account could not open the app; it asks up to six times, five seconds apart, because a new access setting can take a few seconds to apply. The script fails as well if `/`, `/api/health` or `/api/runs` does not answer correctly through the app; `/api/runs` needs the API key, so it only answers when nginx adds the right one.

The API must be deployed first and be public (`scripts/deploy.sh api --public`). The script reads its URL from Cloud Run, and nginx forwards the app's calls without the caller's credentials: it removes a caller's `Authorization` and `X-Serverless-Authorization` headers and sets `X-API-Key` from its own environment (`API_KEY`), replacing any `X-API-Key` the caller sent. So before building anything the script asks the API's `/api/health` (no key needed) without credentials, and stops when the answer is not HTTP 200; it also stops when the key's secret is missing.

The app runs as its own service account, `tm-app`, which has no project or bucket roles, only read access to the API key's secret ([Credentials and secrets](#credentials-and-secrets)). It is public and only serves files and relays requests, so it must not run as the API's `tm-run`, which reads the data bucket and may later get the roles to start pipeline runs. Cloud Run pulls the image and collects the logs with its own service agent, so the app needs no role for either. A project owner creates `tm-app` once with `bash scripts/owner-setup.sh` in Cloud Shell ([owner setup](#once-owner-setup-and-the-wb-key)), which also lets the deploy account deploy as it and creates the API key's secret; until then `scripts/deploy.sh app` stops with that instruction before it builds.

The app holds no data: every call it makes goes to the API, so the API's limits and its request logs apply to the app's traffic too. Its only secret is the API key, which Cloud Run gives its nginx as `API_KEY` and which is never in the image or the pages it serves. Because the app is public, anyone who can open it can use the API through it; the key protects the API's own URL, not the app. nginx also limits the calls per app instance, not per visitor (behind Cloud Run every request seems to come from Google's front end, so a per-visitor limit would not work): 30 requests a second to `/api/` with a burst of 300, and 2 writes (POST, PUT, PATCH, DELETE) a second with a burst of 20; beyond that it answers 429 with the message `{"detail": "Too many requests; try again in a moment."}`, which the app shows. A review screen sends a few calls when it opens, and each step of its threshold slider (0.50 to 1.00 in 0.01 steps) sends two more, the summary and the queue. The page waits 200 ms after the slider rests before it asks, so a drag is a few requests, and the burst of 300 holds a whole drag of 100 requests in a second even without that wait. A reviewer records one decision per click, far below the write limit. nginx passes an upload on to the API while it arrives (`proxy_request_buffering off`) instead of holding it, up to the 26 MB it accepts, in the instance's memory first; the API enforces its own 25 MB limit. It runs at most two instances, and none while idle, so the first request after a pause waits for an instance to start, and for the API's. Redeploying the API does not need an app redeploy, because the API's URL stays the same; deploy the app again when it changes. Its image is tagged with the commit, `-dirty` when `containers/frontend` has uncommitted changes.

### Monitoring

The API writes one log line per request. On Cloud Run each line is a JSON object, which Cloud Logging stores as a structured entry: `severity` (`INFO`, `WARNING` for 4xx responses, `ERROR` for 5xx) and, under `jsonPayload`, `request_id`, `method`, `route` (the endpoint, such as `/api/runs/{run_id}/cells`), `path`, `run_id`, `status`, and `latency_ms`. Errors include their stack trace. Every response returns the request's ID in the `X-Request-ID` header, so a failed call can be found in the logs by its ID. Requests that match no endpoint have the route `unmatched`; besides 404s, that includes browsers' CORS preflight requests (`OPTIONS`), which the CORS layer answers before routing. A call the API key check refuses (HTTP 401, a `WARNING`) has the route `unauthorized`, because it is refused before routing; its `path` is logged as for any request, and the key is not.

To see the logs, run `scripts/deploy.sh logs` (the last 20 requests of the past 30 days), or open the [Logs Explorer](https://console.cloud.google.com/logs/query?project=trustmerge) with this query (it needs access to the project `trustmerge`, so graders see the screenshots below instead); add `severity>=ERROR` for failures only:

```
resource.type="cloud_run_revision"
resource.labels.service_name="trustmerge-api"
jsonPayload.logger="trustmerge.api.request"
```

![Logs Explorer: the service's uvicorn lines and one structured entry per request; the PROPFIND that got 405 is a WARNING, and the Fields panel lists the jsonPayload fields](docs/evidence/ms3-cloud-run/cloud-logging.png)

Cloud Run also logs every request itself, and the service's **Metrics** tab in the [Cloud Run console](https://console.cloud.google.com/run?project=trustmerge) charts request count, latency (p50, p95, p99), errors, instances, CPU, and memory (it also needs project access, so graders see the screenshot below). `GET /api/metrics` gives the API's own view since the instance started: requests, server errors, and latency per endpoint, responses per status, and reviewer decisions per action. It needs no key through the app, so graders can read these live counters with `curl -s $APP/api/metrics` ([Try it](#try-it)). Locally, `curl -s localhost:9000/api/metrics` returns, for example (shortened):

```json
{
  "started_at": "2026-11-09T17:03:29.784397Z",
  "uptime_s": 0.9,
  "requests": 3,
  "by_status": {"200": 2, "404": 1},
  "routes": [
    {"method": "GET", "route": "/api/runs/{run_id}/cells", "requests": 1, "server_errors": 0,
     "latency_ms_p50": 30.85, "latency_ms_p95": 30.85, "latency_ms_max": 30.85}
  ],
  "decisions_recorded": {},
  "latency_window": 1000
}
```

![The service's Metrics tab in the Cloud Run console: request count by status class and request latencies](docs/evidence/ms3-cloud-run/cloud-run-metrics.png)

Locally, `scripts/app.sh logs` shows uvicorn's plain-text access log instead. To see the lines as Cloud Run stores them, run the image with `TM_LOG_FORMAT=json`, for example `docker run --rm -p 127.0.0.1:9000:9000 -e TM_LOG_FORMAT=json trustmerge-api`.

## Run the pipelines on Agent Platform

Two Kubeflow pipelines run the team's containers on Agent Platform (formerly Vertex AI) Pipelines: a training pipeline that trains the confidence model as a Vertex AI custom training job logged in W&B, and an upload pipeline that adds a company source and produces a new run for review. Their code is in [`containers/ml-workflow/`](containers/ml-workflow/), laid out like the course's [`ml-workflow`](https://github.com/dlops-io/ml-workflow) (`src/workflow`). The design is in [`docs/superpowers/specs/2026-11-10-upload-pipeline-design.md`](docs/superpowers/specs/2026-11-10-upload-pipeline-design.md).

### Once: owner setup and the W&B key

| Who | What | Needed for |
|---|---|---|
| A project owner (Farzin) | Run `bash scripts/owner-setup.sh` in [Cloud Shell](https://shell.cloud.google.com) | every pipeline run, and deploying the review app |
| Niloofar | Check that the key in the secret `wandb-api-key` is hers, or add hers (below) | the training run's W&B log |

`scripts/owner-setup.sh` turns on the Agent Platform and Secret Manager services, creates the pipelines' service account `tm-train` and the review app's `tm-app` if they are missing, gives `tm-train` and the team's deploy account the roles the pipelines need (listed in the script; the API's `tm-run` gets the roles to start runs only with `WITH_API_UPLOADS=1`, once the API does that), gives `tm-app` no project or bucket roles and lets the deploy account deploy the app as it ([The review app](#the-review-app)), lets `tm-train` read the secret `wandb-api-key` and no other, creates the secret `trustmerge-api-key` if it is missing and lets `tm-run`, `tm-app` and the deploy account read it ([API key](#api-key)), and sets a bucket rule that deletes upload runs (`runs/upload-*`, `pipeline/upload-*`) after 30 days. It can be rerun safely. A good run prints each binding it added, the secret's versions, the bucket's lifecycle rule, and `owner setup done` as its last line. With `NILOOFAR_EMAIL=<her Google account>` set, it also lets her add versions of the secret.

The W&B key is added by its owner, from her own machine or Cloud Shell, so it passes through nobody else:

```bash
printf %s "$WANDB_API_KEY" | gcloud secrets versions add wandb-api-key --project=trustmerge --data-file=-
```

The training job reads the secret's latest version when it starts, so changing the key needs no rebuild. The key is never a pipeline parameter, a log line or part of an image ([Credentials and secrets](#credentials-and-secrets)).

### Build and deploy

From the repo root, with Docker running and the team's key outside the repo:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=/path/to/trustmerge-key.json
scripts/deploy.sh pipeline-smoke   # optional: one step on the deployed API image, to check permissions and the bucket mount
scripts/deploy.sh bench            # once: upload the benchmark files the pipelines read to gs://trustmerge-data/bench/
scripts/deploy.sh pipelines        # build the ingestion, matching and fusion images for linux/amd64, push them tagged
                                   # with the commit, and upload the compiled upload pipeline for that commit
```

Images are tagged with the commit (`-dirty` when a container has uncommitted changes), so a pipeline always runs the code of one commit. The pipelines run as the service account `tm-train`; every step and the training job get the two buckets mounted at `/gcs/trustmerge-data` and `/gcs/trustmerge-models`, and share files through them.

### The training pipeline

```bash
scripts/deploy.sh train            # the images of the current commit; about 25 minutes
```

| Step | Container | What it does |
|---|---|---|
| Ingestion | ingestion | Maps and normalizes the three benchmark sources with the saved mapping (preprocessing) |
| Matching | matching | Trains one Splink model per pair of sources and clusters the records |
| Fusion | fusion | `fusion-run --method tuned --split validation`: tunes the rules and scores the run against the benchmark's gold answers (evaluation) |
| Features | fusion | `fusion-features`: one row per candidate value, with its label |
| Training | fusion, as a Vertex AI custom training job | `fusion-train --wandb`: trains the calibrated confidence model, logs it to W&B and writes `gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/`, with the benchmark's value checks in `schema/` so `fusion-serve` can serve the folder |

![Agent Platform Pipelines: the run graph of train-20261111-051511, with Ingestion, Matching, Fusion, Features and Training all completed](docs/evidence/ms3-pipelines/training-pipeline.png)

*The run `train-20261111-051511`, the training pipeline run whose model is `UPLOAD_MODEL`: 5 of 5 steps completed in 25 min 15 s, as `tm-train` in `us-central1`. The training job, the model folder and the runs list are in the [evidence](docs/evidence/ms3-pipelines/README.md#screenshots).*

**Evaluation in the pipeline.** It happens twice, and no step acts on the results:

- *The Fusion step* grades the fused values against the benchmark's gold answers with the benchmark's own comparator (MaDI-Bench's code, vendored unchanged) and writes the scores to the run's `scores.json`. `tm-eval` uses the same scoring code, and `containers/fusion/tests/integration/test_scoring_equivalence.py` checks that fusion's cell scoring reproduces the benchmark's `score_fusion`. `tm-eval` itself is not a pipeline step ([evaluation README](containers/evaluation/README.md)).
- *The Training step* evaluates the confidence model out of fold (5 folds split by company, on the validation companies) and writes the results to `metrics.json` in the model folder: calibration (ECE, Brier score, log loss), accuracy with a bootstrap interval, how many values can be auto-accepted at 1%, 2% and 5% error (one-sided 95% upper bound) next to MS2's agreement confidence, and the threshold frozen for the 5% tolerance (`null` when none meets it). `reliability.csv`, `curve.csv` and `curve_rules_pick.csv` hold the reliability table and the accuracy-coverage curves. The main numbers and the charts are logged to W&B.
- *The Gate step decides whether a new model is used* (MS5): `fusion-gate` compares it with the current model on validation, and only a model it accepts reaches the Promote step ([Automatic retraining](#automatic-retraining-ms5)). Before MS5 no step decided this: the upload pipeline used the model named by `UPLOAD_MODEL` until someone changed that line.

As in the course's pipeline, the training step is a small Python component that starts a Vertex AI custom training job and waits for it, so the training shows under **Agent Platform › Training** as a serverless run of its own. The job runs the fusion image itself rather than a separately packaged trainer, so the cloud trains with the same code as the container. It gets the W&B secret's name, never the key; fusion reads the key from Secret Manager when the job starts ([Credentials and secrets](#credentials-and-secrets)). A new model is used only after the Gate step accepts it and Promote names it in `gs://trustmerge-models/current.json` (MS5; `UPLOAD_MODEL` is now the model used while there is no `current.json`).

The Vertex AI training job's configuration (`containers/ml-workflow/model.py`, with the machine, time limit and names set in `cli.py`):

| Setting | Value |
|---|---|
| Job type | Custom container training job (`CustomContainerTrainingJob` in the `google-cloud-aiplatform` SDK), started and awaited by a small Python component (base image `python:3.12-slim`, `google-cloud-aiplatform==2.7.0`) |
| Display name | `trustmerge-fusion-train-<model folder name>`, for example `trustmerge-fusion-train-20261111-051511_tuned_validation_pipeline__logreg` (the console lists it with `-custom-job` added) |
| Image | `us-central1-docker.pkg.dev/trustmerge/trustmerge/fusion:<commit tag>`, the fusion image of the pipeline's commit |
| Command | `fusion-train --run /gcs/trustmerge-data/pipeline/train-<stamp>/runs/<stamp>_tuned_validation_pipeline --out /gcs/trustmerge-models/<stamp>_tuned_validation_pipeline__logreg --bench /gcs/trustmerge-data/bench/madi --wandb` |
| Machine, replicas | `n1-standard-4` (CPU, no accelerator; `TRAIN_MACHINE` in `cli.py`), 1 replica |
| Service account | `tm-train@trustmerge.iam.gserviceaccount.com` |
| Project, region | `trustmerge`, `us-central1` (staging in `gs://trustmerge-data/pipeline_root`) |
| Timeout | 3,600 s |
| Environment | `WANDB_ENTITY`, `WANDB_PROJECT`, and `WANDB_API_KEY_SECRET`, which holds the name of the Secret Manager secret (`projects/trustmerge/secrets/wandb-api-key/versions/latest`), not the key |
| Storage | The buckets `trustmerge-data` and `trustmerge-models` are mounted at `/gcs/<bucket>`, as for every step |

`UPLOAD_MODEL` is the model of `train-20261111-051511`, the training pipeline rerun on Andrew's three-stage matcher with one record per source in a cluster (images of commit `644d79b40a3e`; W&B run [`m41d6019`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/m41d6019); the project is private to the team, and [the screenshot](docs/evidence/ms3-pipelines/training-wandb.png) shows the run). No threshold of this model meets any tolerance, so its `model.json` records none, upload runs write `"threshold": null` to `run.json`, and the API and the app accept nothing in them by default: every value of an upload run goes to review. The one deployed upload run, `upload-20261110-024317-0d48`, predates this model and its `run.json` still has threshold 0.957, so the app does accept values in it. The model reads matching's probabilities and cluster sizes, so it has to be trained on the clusters of the matcher the upload pipeline runs:

| Matcher the model was trained on | Labelled candidates | Fusion accuracy | Lowest error bound | Threshold at 5% |
|---|---|---|---|---|
| Before the three-stage version (`train-20261110-0242`) | 992 | 0.777 | 4.6% (135 accepted, 2 wrong) | 0.957 |
| Three-stage (`train-20261110-190909`) | 1,113 | 0.764 | 9.4% (203 accepted, 12 wrong) | none |
| Three-stage, one record per source (`train-20261111-051511`, in `UPLOAD_MODEL`) | 1,076 | 0.819 | 5.7% (108 accepted, 2 wrong) | none |

The three-stage matcher puts more true pairs in one cluster (295 of 335, against 270), but the model's most confident values are now wrong more often. Local reruns point at the matcher's change as a whole rather than one setting: with the cutoff back at 0.01 the lowest bound is 5.7%, and on Andrew's own clusters 6.4% ([evidence](docs/evidence/ms3-pipelines/README.md#training-pipeline-on-the-three-stage-matcher-train-20261110-190909)). The bounds rest on a few errors among about 150 to 200 accepted values, so small changes move them past 5%.

A cause was found afterwards in matching's cluster step: at cutoff 0.001, weak links chained different companies into one cluster, which added wrong candidate values. Matching now keeps each cluster to one record per source. On those clusters fusion's accuracy is 0.819 (0.777 with the MS2 matcher), and the model's (`train-20261111-051511`) lowest error bound is 5.7% (108 accepted, 2 wrong, where 124 would be needed), the same as clustering at cutoff 0.01 without the rule, so it still meets no 5% threshold ([evidence](docs/evidence/ms3-matching-one-per-source/README.md)). The cloud run `train-20261111-051511` reproduces the local run exactly: the same clusters (`membership.csv` byte-identical to the DVC copy), accuracy and bound. The two wrong values among the 108 are values every source agrees on and the benchmark's answer doesn't, so they don't depend on matching.

The first cloud run, `train-20261110-0242`, trained a model that matches the one trained locally from the same code: 992 labelled candidates, threshold 0.957, 135 values auto-accepted at 5% error, calibration error (ECE) 0.029 ([evidence](docs/evidence/ms3-pipelines/README.md)). These are out-of-fold scores on the benchmark's validation companies, the same companies the threshold was frozen and the rules tuned on, so they are validation results, not held-out ones (the test split is run once, at MS5).

### Automatic retraining (MS5)

**15 December result:** The [cloud run](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49652175592) promoted `20261215-214306_tuned_validation_pipeline__logreg` for the upload pipeline and future validation gates. The worker's separate model copy was not updated. Neither model found a threshold that met the 5% error limit, so the calibrated method still sends every value to review. After the run we cleared the two GitHub variables and disabled the retraining provider. Future paid runs require reconfiguration.

The calibrated confidence model is retrained when what it is trained from changes, and a new model replaces the one in
use only if a validation gate accepts it. As in the course's ML pipeline workflow (`cheese-app-v4`,
`.github/workflows/ml-pipeline.yml` and `scripts/run-ml-pipeline.sh`, which train into `models/<run>/` and then point
`models/latest` at it), the [Retrain workflow](.github/workflows/retrain.yml) does it on GitHub Actions:

| When | What runs |
|---|---|
| A push to `main` that changes the code of ingestion, matching, fusion or ml-workflow (not only tests or Markdown) | The four parts' full checks (`scripts/check.sh --suite full`), then `scripts/deploy.sh pipelines` (images of this commit) and `scripts/deploy.sh train` |
| A push to `main` that changes the benchmark inputs (`data/raw/madi/`, `data/normalized/schema_mapping.csv`) | The same, after `scripts/deploy.sh bench` uploads them to `gs://trustmerge-data/bench/` |
| **Actions › Retrain › Run workflow** | The same, by hand; `compile_only` compiles the pipeline and stops; `upload_bench` uploads the benchmark first |

`scripts/retrain_select.py` decides which pushes retrain, and `scripts/test_retrain_select.py` tests it (the Tests
workflow runs it on every PR). The DVC pointers (`data/runs.dvc`, `data/matching.dvc`) record outputs of local runs,
which the pipeline does not read, so they do not start a retrain. One retrain runs at a time; a later push waits
instead of cancelling a pipeline that is already running.

The training pipeline now has seven steps: Ingestion → Matching → Fusion → Features → Training → **Gate** → **Promote**.

- **The current model** is the folder `gs://trustmerge-models/current.json` names; while there is none, the pinned
  `UPLOAD_MODEL` (`20261111-051511_tuned_validation_pipeline__logreg`). Model folders are never changed after
  training, and each step that uses the current model reads `current.json` when it starts, so nothing has to be seeded
  and no step sees a half-copied model ([how](containers/ml-workflow/README.md#validation-gate-and-promote)).
- **Gate** runs `fusion-gate` from the fusion image on the new model folder and the current one, and writes the
  decision to `<new model>/gate.json` with `--out` (PR #98). The checks are the ones in
  [Validation gate](#validation-gate-only-models-that-meet-the-thresholds-are-deployed). A model that fails one is
  rejected: `fusion-gate` exits 1, the Gate step fails, and Promote does not run. A missing folder or metric exits 2
  and fails the step the same way. A model with no 5% threshold can pass, but auto-accepts nothing. Until `main`'s
  `fusion-gate` has `--out` and the `decision` field (PR #98), the workflow trains nothing and says why.
- **Promote** runs only after Gate succeeded, and checks `gate.json` again: when the decision is `deploy`, it rewrites
  `gs://trustmerge-models/current.json` in one write (the model, the gate's decision, the commit, the time, and the
  model it replaced). It copies nothing.
- What uses the current model: the upload pipeline's calibrated fusion, the next Gate, and the worker, which uses the
  folder `/data/models/current.json` names when both are on its data share (copied by hand,
  [worker README](containers/worker/README.md#the-calibrated-model)) and the pinned model otherwise
  (`TM_CALIBRATED_MODEL_DIR` still overrides both).

```bash
scripts/deploy.sh current                 # which model is in use, and the gate decision that put it there
scripts/deploy.sh promote <model folder>  # by hand, without the gate: a rollback to the "previous" model in current.json
```

The workflow's summary page shows the training run's model folder and `gate.json`, and the current model.

**One-time setup** (someone with IAM rights in the `trustmerge` project; until it is done, a push only notes that
retraining is not set up, and a manual run fails with that message):

1. Check `scripts/deploy.sh current` before starting. The pinned `UPLOAD_MODEL` is the fallback only when there is no `current.json`.
2. Create a workload identity provider for GitHub in the pool `trustmerge-github`, limited to this repository's `main`
   branch (attribute condition `assertion.repository == "Niloofark/AC215_TrustMerge" && assertion.ref == "refs/heads/main"`),
   like the `production-release` provider the release workflow uses ([release identity](infra/cloud-run/release/README.md)).
3. Create a service account for retraining (for example `tm-github-retrain`) that the provider may impersonate, with:
   `roles/aiplatform.user` (submit pipeline and training jobs), `roles/iam.serviceAccountUser` on `tm-train` (run them
   as `tm-train`), `roles/artifactregistry.writer` on the `trustmerge` repository (push the images),
   `roles/storage.objectAdmin` on `trustmerge-models` and `roles/storage.objectUser` on `trustmerge-data` (compiled
   templates, the benchmark, `current.json`).
4. Set the repository variables `TRUSTMERGE_RETRAIN_WIF_PROVIDER` (the provider's full name,
   `projects/<number>/locations/global/workloadIdentityPools/trustmerge-github/providers/<name>`) and
   `TRUSTMERGE_RETRAIN_SA` (the account's email).

To turn automatic retraining off, empty either variable or disable the workflow. Each run costs about one training
pipeline run (about 25 minutes, mostly on the 16-CPU matching step; see [Cost](#cost)).

### The upload pipeline

The upload pipeline adds a source of companies to the three benchmark sources and makes a new run to review: ingestion maps and normalizes all four, matching pairs the new source with each of the others, and calibrated fusion, with the current model (the folder `gs://trustmerge-models/current.json` names), writes the run to `gs://trustmerge-data/runs/upload-<time>-<id>/`, where the deployed API lists it. From the terminal:

```bash
scripts/deploy.sh upload <csv> <source> [<mapping.csv>]   # paths from the repo root
scripts/deploy.sh upload docs/evidence/ms3-pipelines/sample_upload.csv sample_upload \
    docs/evidence/ms3-pipelines/sample_upload_mapping.csv     # the sample: ten companies, about 15 minutes
```

The mapping file (ingestion's format) says which column is which attribute; without it, Gemini maps the new source's columns. A source named like a benchmark source (`forbes`) replaces it in that run. A new source is usually too small for matching to train a model on, so its pairs borrow one trained in the same run, with a stricter cutoff ([matching README](containers/matching/README.md#when-a-pair-of-sources-cant-be-trained)). Upload runs and their work folders are deleted after 30 days, and the app never opens one by default. Starting such runs from the app, and pasting an excerpt for Gemini to extract, come after MS3 ([design](docs/superpowers/specs/2026-11-10-upload-pipeline-design.md)).

### Cloud and local runs

```bash
scripts/deploy.sh local-check <run_id>
```

downloads a cloud upload run's inputs, the benchmark files and the current model, reruns its three steps on this machine with the same images and arguments, and compares the two `fused.csv` files. For the first cloud upload run, `upload-20261110-024317-0d48`, they are identical (11,169 rows; [output](docs/evidence/ms3-pipelines/local-check.txt)).

### Cost

Both Cloud Run services scale to zero, so no instance runs while they are idle; the API runs at most one instance and the app at most two. A training pipeline run takes about 25 minutes (25 min 15 s for `train-20261111-051511`), of which the training job, on an `n1-standard-4` machine, takes about a minute. Upload runs and their work folders are deleted after 30 days by a bucket rule.

## Run the whole pipeline

From the root of a Git clone, with Git available and Docker running:

```bash
scripts/pipeline.sh run
```

The script runs these stages in order, stopping if any command fails:

1. Ingestion rewrites `data/normalized/` from the pinned MaDI-Bench inputs ([Run ingestion](#run-ingestion)).
2. Matching trains one Splink model per pair of sources and writes clusters to `data/matching/` ([matching README](containers/matching/README.md)). It peaks at about 8 GiB of memory, so give Docker Desktop 12 GB or more.
3. Fusion uses matching's clusters (`--clusters pipeline`) and the tuned rules on the 100 validation companies, writing `data/runs/<run_id>/` ([fusion README](containers/fusion/README.md)). Fusion chooses a unique run ID, so repeated runs can start in the same minute.
4. The API and web server start without rerunning batch dependencies. The command waits for the API to be healthy and the web server to be running, then prints their URLs. Open http://localhost:3000 and select the newly generated run in the run selector; API docs are at http://localhost:9000/docs. Fusion prints its exact `run_id=` in the terminal and saves it in the run folder's `run.log`. Selection stays in the app so the launcher does not guess which concurrent run is yours from the newest folder.

The script enables the `pipeline` and `matching` profiles so Compose can resolve the service definitions, while `--no-deps` keeps each stage explicit. Stage logs appear in the terminal. Fusion saves its own `run.log` and `manifest.json` in the run folder, and matching saves its manifest in `data/matching/`. The Git commit is passed to matching and fusion, with `-dirty` appended when the working tree differs. DVC recording is a separate step.

Record generated runs explicitly. If you need the shared runs, restore them with `scripts/data.sh pull` **before** running the pipeline. Then:

```bash
scripts/data.sh record         # check shared data and run completeness, then update the pointer
scripts/data.sh push           # needs the team key; upload before pushing the Git pointer
git add data/runs.dvc          # commit this pointer with the corresponding changes
```

`scripts/data.sh record` requires installed DVC (`scripts/data.sh setup`) and checks individual DVC entries before updating the pointer. It allows added or modified outputs, but stops for missing cache entries or deleted, renamed, or unknown entries in either committed or uncommitted changes. If shared data is missing, back up new local run folders **outside `data/runs/`**, run `scripts/data.sh pull`, restore the backed-up complete run folders, and retry `scripts/data.sh record`. If the local `data/runs.dvc` was already rewritten to omit shared runs, restore that pointer from a trusted Git commit before pulling.

It also refuses a fusion folder containing `run.log` without its completion manifest, `manifest.json`; imported runs without `run.log` are allowed. After a failed fusion run, inspect the incomplete folder and manually remove it or move it outside `data/runs/` before recording. Cleanup is manual. See [Data versioning](#data-versioning) for setup.

`scripts/pipeline.sh run` is the full MS2 pipeline. The oracle comparison is intentionally separate: run `scripts/pipeline.sh ingest` to refresh normalized inputs, `scripts/pipeline.sh fusion` to measure fusion alone with the benchmark's gold clusters, and `scripts/app.sh up` when you need the review app. The gold clusters are not a perfect oracle: some also hold records of other companies ([evidence](docs/evidence/ms2-run/README.md#gold-clusters-are-not-clean)). Matching's output, `data/matching/`, is versioned with DVC (`data/matching.dvc`), and a pipeline run's `manifest.json` also records the sha256 of the `membership.csv` it read. `scripts/pipeline.sh match` reruns matching alone on the committed `data/normalized/`, and `scripts/pipeline.sh eval matching --membership /data/matching/membership.csv` grades its clusters.

Each stage is a plain Docker Compose command; [scripts/pipeline.sh](scripts/pipeline.sh) lists them.

Without active batch profiles, a plain `docker compose up` starts the API, the web server, Redis and the worker, like `scripts/app.sh up`. Compose still supports its optional batch profiles, but the script's sequential commands enforce stage success before app startup.

The simplified `just run` recipe, which `scripts/pipeline.sh run` replaced with the same commands, was verified on 2026-10-20, producing `20261020-2313_tuned_validation_pipeline`. This run used base commit `652b07d` plus the uncommitted PR working-tree changes before they were committed; its manifest therefore records `652b07dfd7804a009d51e3706d990dcd781982d3-dirty`. Its [console output](docs/evidence/ms2-docker/simple-run/console.log) records the sequential batch jobs and healthy app startup; the [run manifest](docs/evidence/ms2-docker/simple-run/manifest.json) records pipeline clusters, input hashes, and Git provenance. The API served the new run, the frontend responded, and `data/runs.dvc` stayed unchanged.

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

Both outputs were then graded in Docker on the validation split (today: `scripts/pipeline.sh eval` with the same arguments):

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

These are MS2's numbers, on the matcher before Andrew's three-stage version. The modeling work MS2 planned for MS3 ([project plan](docs/plan.md#7-roadmap-after-ms2), [decision log](docs/decisions.md)), and where each item stands:

- **Matching recall** (done): Andrew's three-stage matcher puts 292 of the 335 true validation pairs in one cluster (0.872, was 0.806), and fusion's confidence model reads its match probabilities from `pairs.csv` ([matching README](containers/matching/README.md#performance-companies-base-validation)).
- **Calibrated confidence** (done): a logistic regression on candidate features (agreement, source, recency, value validity, match probability), calibrated out-of-fold on validation, replaces the agreement share. Fusion writes it as the `score` column, which the API uses as the confidence ([Train the confidence model](#train-the-confidence-model)). Retrained on the three-stage matcher's clusters, it meets no 5% threshold yet ([The training pipeline](#the-training-pipeline)).
- **Jev comparison.** A live provider check on synthetic records passed. Real MaDI-Bench records are approved for Jev. On the 100 validation companies, Jev picks values about as well as the tuned rules (accuracy 0.777 against 0.783). With questions that match the gold and a "none of these" option, its probability ranks right values above wrong ones better than source agreement (AUC 0.778 against 0.648, a gain of +0.13 with a 95% interval of +0.06 to +0.20), but it still accepts nothing at the 5% bound. The questions were changed after looking at Jev's errors on these same companies, so this is a validation result that the MS5 test split must confirm. It costs about US$0.004 per 100 companies, at 0.24 s per request (median). The held-out evaluation is scheduled for MS5. [Jev evidence](docs/evidence/ms4-jev/README.md) · [Decisions 29 and 33](docs/decisions.md) · [Provider smoke result](docs/shared_formats/jev/README.md#live-smoke-result)
- **Versioning** (partly done): `data/matching/` is versioned with DVC (`data/matching.dvc`), like `data/runs/`; `data/eval/` and the review decisions in `data/reviews/` are not yet.
- Done before MS3, since the 10/19 run: the matching container (PR #16) and the evaluation container `tm-eval` (PR #17), whose scorer gives the same accuracy as fusion's; and the engine and the API now group equal values the same way.

## Run ingestion

From the repo root, with Docker running:

```bash
scripts/pipeline.sh ingest    # build the ingestion image, then map, normalize, and write data/normalized
```

`scripts/pipeline.sh ingest` runs the one-shot `ingestion` Compose service. It is in the `pipeline` profile, so `scripts/app.sh up` does not start it. The service mounts `data/` at `/data` and `data/raw` read-only, runs `cli.py`, and exits nonzero when a step fails. The container runs as uid 1000, like the course containers. Docker Desktop on macOS and Windows handles file ownership itself; on a Linux host, `data/normalized/` must be writable by uid 1000, which it is when your own uid is 1000 (check with `id -u`).

The default input is the Companies `base` dataset. Results appear in `data/normalized/`: 10,085 DBpedia, 2,000 Forbes, and 1,931 FullContact records, plus `sources.json` and `manifest.json` (see [Data versioning](#data-versioning)). The saved `schema_mapping.csv` lets teammates rerun ingestion without Gemini credentials, so the Compose service passes none. An incompatible cached mapping fails validation; rerunning schema matching requires GCP credentials and the ingestion development shell (`containers/ingestion/docker-shell.sh` with `GOOGLE_APPLICATION_CREDENTIALS` set). See the [ingestion README](containers/ingestion/README.md) for setup and normalization details.

Raw MaDI inputs, normalized CSVs, and the mapping are intentionally tracked in Git so a checkout is usable. Regenerate and commit affected CSVs with normalization changes. Other generated artifacts remain ignored. Input provenance and the pinned MaDI revision are recorded in [SOURCE.md](data/raw/madi/SOURCE.md).

## Data versioning

Git versions the inputs and the normalized tables, which are small and needed from a clean clone. DVC versions generated outputs: `data/runs/` and `data/matching/`.

| What | Versioned with | Notes |
|---|---|---|
| `data/raw/madi/` | Git | MaDI-Bench inputs copied unchanged from commit `062058d09c8abd97026e6d4e9908b433753f58d3` ([SOURCE.md](data/raw/madi/SOURCE.md)) |
| `data/normalized/*.csv` | Git | The normalized source tables and the cached `schema_mapping.csv`, rewritten by `scripts/pipeline.sh ingest` |
| `data/normalized/manifest.json` | Git | Written by ingestion: the container, `code_version` from its `pyproject.toml`, the MaDI-Bench and PyDI commits, whether the schema mapping was `cached` or `generated` (with the Gemini model set in `cli.py`), and the path and sha256 of every file ingestion read and wrote |
| `data/normalized/sources.json` | Git | Per-source `date_published`, `coverage_start`, and `coverage_end`, in the format fusion reads ([team guide](docs/TrustMerge_Team_Guide.pdf), section 5.2) |
| `data/runs/` | DVC (`data/runs.dvc`) | Fusion runs from `scripts/pipeline.sh run` and the imported `p1_stored` from `scripts/pipeline.sh import-p1`. Record complete runs explicitly with `scripts/data.sh record`, upload with `scripts/data.sh push`, then commit the pointer. `scripts/data.sh pull` restores the runs without rerunning the pipeline or cloning MaDI-Bench |
| `data/matching/` | DVC (`data/matching.dvc`) | Matching's output, with its manifest (below). After a matching change, record it with `dvc add data/matching`, upload with `scripts/data.sh push`, then commit the pointer (commands below) |
| `data/eval/` and the reviewer decision logs | Not yet | Evaluation and the app write them now; each evaluation result records its own version (below). Track a top-level folder with `dvc add data/<name>`. Snapshot the decision logs before a milestone or retraining, since the app appends to them continuously |

`manifest.json` and `sources.json` have no timestamps and sorted keys, so rerunning `scripts/pipeline.sh ingest` on the same inputs writes byte-identical files and `git diff data/normalized` shows only real changes. `scripts/check.sh ingestion` fails when the committed manifest no longer matches the committed files. Commit `data/normalized` after `scripts/pipeline.sh ingest`.

`sources.json` comes from each source's `<source>_metadata.json` (schema.org `datePublished` and `temporalCoverage`). All three Companies sources have both fields. `trust` is always `null`: it is an optional user preference that the metadata does not hold. A missing metadata file or field is written as `null`, not guessed. `date_published` is the benchmark's release date (2016-06-09 for all three), not the date of the values; fusion uses `coverage_end` as each source's date.

DVC pointers are top-level only: Git keeps `data/<name>.dvc` visible (for example `data/runs.dvc` and `data/matching.dvc`), but not pointers inside a folder such as `data/runs/<run_id>.dvc`. Track a whole output folder; DVC's cache stores each unchanged file once. The default remote `storage` is committed in `.dvc/config`: `gs://trustmerge-dvc/dvc`, a private bucket in GCP project `trustmerge` (`us-central1`). Pushing and pulling need the team service-account key for `trustmerge-service-account@trustmerge.iam.gserviceaccount.com`; ask a teammate for it. In a new checkout:

```bash
scripts/data.sh setup                          # install DVC 3.67.1; the remote is already configured
dvc remote modify --local storage credentialpath /path/to/key.json
scripts/data.sh pull                          # download DVC-tracked data, such as data/runs
scripts/data.sh status                        # local changes, then what differs from the remote
```

To track a new output folder, or record a changed one, add it, upload the data, then commit and push the pointer:

```bash
dvc add data/matching && git add data/matching.dvc
scripts/data.sh push                          # upload before pushing the commit, so the pointer never refers to missing data
```

`--local` writes the key's path to `.dvc/config.local`, which Git ignores; keep the key itself outside the repo and never commit it. Exporting `GOOGLE_APPLICATION_CREDENTIALS` with the key's path also works. `scripts/data.sh setup` installs `dvc` as a uv tool; if it is not on your PATH, run `"$(uv tool dir --bin)/dvc"` instead. Without a default remote, `scripts/data.sh push`, `pull`, and `status` stop with a message saying how to set one. DVC is not part of `scripts/check.sh` or CI.

`scripts/data.sh push`, `pull`, and `status` default `GRPC_VERBOSITY` to `ERROR` to suppress gRPC transport info messages, including the repeated fork-handler notices. Errors remain visible. To enable info logging for debugging, run `GRPC_VERBOSITY=INFO scripts/data.sh push` (or the corresponding pull/status command).

| Container | Reads | Version recorded in |
|---|---|---|
| ingestion | `data/raw/madi/use cases/companies/base/input/` and the cached `data/normalized/schema_mapping.csv` | `data/raw/madi/SOURCE.md` and `data/normalized/manifest.json` |
| matching | `data/normalized/*.csv` and, from `data/raw/madi/`, the target schema | `data/matching/manifest.json`: library versions, settings (cutoff, minimum training pairs, borrowed cutoff, match share, seed, sample size), the Git commit (`GIT_SHA`, set by `scripts/pipeline.sh run` and `scripts/pipeline.sh match`), and the sha256 of every input and of `candidates.parquet`, `pairs.csv`, `membership.csv`, `metrics.json`, `block.json`, and `score.json` (not the saved models). `metrics.json` records the blocking and how each pair of sources was trained. A fusion run on these clusters records the sha256 of the `membership.csv` and `pairs.csv` it read |
| fusion | `data/normalized/*.csv`, `sources.json`, and, from `data/raw/madi/`, the gold clusters, the gold labels, the GICS taxonomy, and the raw source tables (only to classify errors); with `--clusters pipeline` (as used by `scripts/pipeline.sh run`), matching's `data/matching/membership.csv` replaces the gold clusters | A `manifest.json` in each run folder ([team guide](docs/team_guide.md), section 5.6): code version, Git commit, MaDI-Bench commit and gold version, split, method, clusters, parameters, and the sha256 of every normalized input. The run folders are versioned through `data/runs.dvc` |
| evaluation | A run folder (`fused.csv`, `membership.csv`) or a `membership.csv`, and the MaDI-Bench gold in `data/raw/madi/` | Each result in `data/eval/` records the evaluation version, the MaDI-Bench commit, the Git commit, and the sha256 of every input |
| api | Stored fusion runs and its own reviewer decisions under `data/`, plus a bundled P1 sample run committed with its code; the [API README](containers/api/README.md) has the layout | Not recorded by the API itself: it serves whichever run folders exist. `data/runs/`, which holds the fusion and imported runs, is tracked by DVC; the decision logs are not yet. Its code, the sample, and its dependencies are fixed by the Git commit and `containers/api/uv.lock` |
| frontend | Nothing from `data/`; it calls the API | The Git commit, `package-lock.json`, and the API contract snapshot `containers/frontend/openapi.json` |

## Import the stored P1 fusion run

The committed MaDI subset contains inputs. To obtain upstream's stored outputs, create a separate clone under the ignored `data/upstream/` directory and check out the same pinned revision:

```bash
git clone --filter=blob:none --no-checkout https://github.com/wbsg-uni-mannheim/MaDI-Bench.git data/upstream/madi
git -C data/upstream/madi sparse-checkout set "use cases/companies/base/output"
git -C data/upstream/madi checkout --detach 062058d09c8abd97026e6d4e9908b433753f58d3
scripts/pipeline.sh import-p1 data/upstream/madi
```

This writes `data/runs/p1_stored/`, which the app can load. The import requires Docker Compose. You can also supply the path through the environment: `MADI_DIR=data/upstream/madi scripts/pipeline.sh import-p1`. Relative import paths are resolved from the repository root. Quote paths that contain spaces, for example `scripts/pipeline.sh import-p1 "/path/to/MaDI Bench"`.

The imported run is versioned with DVC, so teammates with the service-account key can run `scripts/data.sh pull` instead. After a reimport changes it, run `scripts/data.sh record` and `scripts/data.sh push`, then commit `data/runs.dvc`. Fusion runs share the folder and the pointer, so `scripts/data.sh record` records both. `scripts/data.sh pull` restores `data/runs/` to the pushed version and can replace run folders that were never added, so record and push the runs you want to keep first.

## Develop inside a container

Every part can be developed without installing Python, uv or Node. You need Git, a Bash terminal, and Docker:

- **macOS:** Docker Desktop. Matching needs 12 GB of memory or more under *Settings → Resources*.
- **Windows:** Docker Desktop with the WSL 2 backend, and a WSL terminal. Turn on *Settings → Resources → WSL integration* for your distribution, and clone the repository inside WSL rather than onto `C:\`, where file access from containers is slow. For matching, give WSL 12 GB of memory or more with `memory=12GB` under `[wsl2]` in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`.
- **Linux:** Docker Engine with your user in the `docker` group (not `sudo`, rootless Docker or Podman, which map file ownership differently), or Docker Desktop.

Each container has a `docker-shell.sh` that builds a development image (the part's image plus its test tools, Git and the GitHub CLI) and opens a shell in it. Run it from any folder:

| Part | Start the shell | Container (to attach an editor) | In the shell | Python interpreter | Port |
|---|---|---|---|---|---|
| API | `containers/api/docker-shell.sh` | `trustmerge-api-dev` | `uvicorn_server`, `pytest`, `ruff check .` | `/.venv/bin/python` | 9000 |
| Frontend | `containers/frontend/docker-shell.sh` | `trustmerge-frontend-dev` | `npm run dev -- --host`, `npm run lint`, `npm test`, `npm run build` | none (Node 22) | 5173 |
| Ingestion | `containers/ingestion/docker-shell.sh` | `trustmerge-ingestion-dev` | `python cli.py`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Matching | `containers/matching/docker-shell.sh` | `trustmerge-matching-dev` | `python cli.py`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Fusion | `containers/fusion/docker-shell.sh` | `trustmerge-fusion-dev` | `fusion-run`, `pytest -q` | `/home/app/.venv/bin/python` | |
| Evaluation | `containers/evaluation/docker-shell.sh` | `trustmerge-evaluation-dev` | `tm-eval ...`, `pytest -q` | `/home/app/.venv/bin/python` | |
| ML workflow | `containers/ml-workflow/docker-shell.sh` | none (no fixed name) | `python cli.py -h`, `pytest -q` | `/.venv/bin/python` | |

The ML workflow shell differs from the others: it has no fixed container name, no `/devhome` volume and no `/data` mount, and it mounts `.git` read-only, so commit and push from your computer. With `GOOGLE_APPLICATION_CREDENTIALS` set, it mounts the key read-only and signs gcloud in ([ML workflow README](containers/ml-workflow/README.md#open-the-shell)). The rest of this section describes the other parts' shells.

The shell starts in `/repo/containers/<part>`. The whole repository is mounted at `/repo`, so edits on your computer and in the container are the same files, and the repository's `data/` folder is also at `/data`, where the pipeline steps read and write by default. `data/raw` is read-only in the container. You can commit, push and open pull requests from the shell ([Git, GitHub and Claude Code in the shell](#git-github-and-claude-code-in-the-shell)). Leaving the shell with `exit` stops and removes the container. Arguments run a one-off command instead of a shell, for example `containers/fusion/docker-shell.sh pytest -q`; in ingestion and matching, a first argument that is a `.py` file or a Python option goes to Python, as in `containers/matching/docker-shell.sh -m pytest -q` or `cli.py`. The scripts build for your machine's processor; `PLATFORM=linux/amd64 containers/fusion/docker-shell.sh` builds for Intel, like the course VM, which is emulated and slower on ARM machines.

Code changes need no rebuild. Save a file and rerun the command in the open shell; `uvicorn_server` and `npm run dev` reload on their own. From another terminal on your computer, or from a coding agent such as Claude Code, run a command in the open shell with `docker exec`, for example `docker exec trustmerge-fusion-dev pytest -q`. The script itself rebuilds the image only when the Dockerfile or the dependencies change. The Compose app (`scripts/app.sh up`) is different: it runs the code copied into its images, so it picks up code changes only when you run `scripts/app.sh up` again.

To work on the API and the frontend together, start `uvicorn_server` in the API shell and `npm run dev -- --host` in the frontend shell, then open http://localhost:5173. The frontend's dev server forwards `/api` to the API shell. The API shell uses port 9000, so stop the Compose app (`scripts/app.sh down`, or the command below) before opening it. Several parts can be open at once, each in its own terminal and attached window; only one container at a time can use port 9000 or 5173.

### Connect an editor

Any editor works, including PyCharm: edit on your computer, where the container sees each change right away, and run commands in the shell.

For autocomplete, debugging and running tests from the editor, VS Code and Cursor can connect to a running shell. Open the part's shell in a terminal first, for example `containers/api/docker-shell.sh`, and leave it open, because the container only exists while the shell runs. Then:

1. Install the **Dev Containers** extension (`ms-vscode-remote.remote-containers`). This is needed once.
2. Run **Dev Containers: Attach to Running Container...** from the command palette (`Ctrl+Shift+P`, or `Cmd+Shift+P` on macOS) and pick the part's container from the table above, such as `trustmerge-api-dev`. You can also attach from the **Remote Explorer** sidebar, under **Dev Containers**. A new window opens inside the container; the first attach to each new shell can take a minute while VS Code installs its server there.
3. Open the part's folder, such as `/repo/containers/api` (**File → Open Folder**), so the editor's test runner uses that part's settings.
4. Install the Python extension in that window with **Install in Container**.
5. Run **Python: Select Interpreter**, choose **Enter interpreter path**, and enter the interpreter from the table above.

For the frontend, skip steps 4 and 5: VS Code's built-in TypeScript support works in the container.

The window works inside the container, as over SSH but without an SSH server: its terminal, autocomplete, debugger and test panel all use the container's tools. Edits you make there are saved to your clone, because `/repo` is your clone mounted into the container. Files saved anywhere else in the container, except your home folder `/devhome`, are lost when the shell exits. To skip steps 3 and 4 next time, run **Dev Containers: Open Attached Container Configuration File** while attached and save the folder and extensions, as here for the API. VS Code keeps the file for that image:

```json
{
  "workspaceFolder": "/repo/containers/api",
  "extensions": ["ms-python.python"]
}
```

Every development image includes Git, so the attached window's Source Control view shows changed lines in the margin, diffs and history, and commits and pushes once you have signed in to GitHub ([below](#git-github-and-claude-code-in-the-shell)). The part's folder is inside the repository, so VS Code first asks whether to open the repository in the parent folders; choose **Always** once, or **Yes** each time. In a `git worktree` checkout, Git does not work in the container, because its `.git` file points to a path on your computer. Leaving the shell with `exit`, or closing its terminal, stops the container and disconnects the window.

### Git, GitHub and Claude Code in the shell

You can commit, push and open pull requests from any part's shell, or from a window attached to it. Each shell's home folder is `/devhome`, a Docker volume named `trustmerge-devhome` that every part's shell shares and that outlives the container, so you sign in once. One-off commands, such as `scripts/check.sh` and CI, don't get this volume. The development images include Git and the GitHub CLI (`gh`), which is also Git's login for github.com; the images Compose builds don't include `gh` or `/devhome`. In the shells, github.com SSH addresses (`git@github.com:...`) go over HTTPS with that login, because the images have no SSH; your clone's settings on your computer stay as they are. Shells opened with `PLATFORM` use their own home volume, such as `trustmerge-devhome-linux-amd64`, so you sign in there separately.

Once per person, in any part's shell:

1. **Git name and email.** The shell uses the ones set on your computer (`git config --global user.name "Your Name"` and `user.email` there). If your computer has none, run the same commands in the shell; they are saved in `/devhome`. When both are set, your computer's are used.
2. **GitHub.** Run `gh auth login`, choose **GitHub.com** and **HTTPS**, then **Login with a web browser**: open the address it shows on your computer and enter the code. You can paste a token at the same prompt instead. After that, `git push` and `gh pr create` work in every part's shell.
3. **Claude Code (optional).** In VS Code, install the Claude Code extension in the attached window (**Install in Container**) and sign in. VS Code keeps its server and extensions in your home folder, `/devhome`, so the extension and your login are there in every part's shell. Without VS Code, `curl -fsSL https://claude.ai/install.sh | bash` installs the command-line version into `/devhome` the same way. Nothing is installed if you skip this step.

Anything that runs in the shell, including the project's dependencies and Claude Code, can use these logins, and a `gh auth login` login reaches every repository your GitHub account can access. GitHub's tokens limited to one repository don't work for collaborators on a personal repository like this one. Code in the shell can also change files in `.git` that Git on your computer runs, such as hooks and settings, and those changes don't show in `git status`. To sign out everywhere, close every shell and run `docker volume rm trustmerge-devhome`.

## Development and checks

`scripts/check.sh` runs the same checks as CI, each inside its part's development container, so it needs only Docker.
[docs/testing.md](docs/testing.md) describes the testing strategy, what each part's tests cover, the coverage
numbers, how CI reports results, and a manual test script.

```bash
scripts/check.sh                 # every part except e2e, stopping at the first failure
scripts/check.sh --suite unit api # fast API checks used on PR updates
scripts/check.sh api frontend    # full component checks for these parts
scripts/check.sh e2e             # system tests: starts the app, runs pytest (HTTP) and Playwright against it, stops it
```

Every Python part runs `uv lock --check`, Ruff lint and format checks, and pytest with line coverage, which fails under
50% and writes `report.xml` and `coverage.xml` to `containers/<part>/`.

| Part | What `scripts/check.sh <part>` checks |
|---|---|
| `ingestion` | Lock, Ruff, coverage; offline tests, including `& Co.` name handling and cached mapping validation |
| `matching` | Lock, Ruff, coverage; tests with small made-up sources and the committed benchmark schema |
| `fusion` | Lock, Ruff, coverage; tests (benchmark-equivalence tests run when a full MaDI-Bench clone is present) |
| `evaluation` | Lock, Ruff, coverage; tests against the committed benchmark gold |
| `ml-workflow` | Lock, Ruff, coverage; tests that the pipelines compile to the shape Agent Platform runs |
| `api` | Lock, Ruff, coverage; tests, including one that `containers/frontend/openapi.json` matches the API |
| `frontend` | ESLint; unit tests; type check and production build; generated API types match `openapi.json`; `nginx -t` passes on the configuration the runtime image renders (the script builds that image under its own tag and removes it again) |
| `compose` | `docker-compose.yml` parses with and without the batch profiles |
| `e2e` | Not run by default. Starts its own Compose project (`<project>-e2e`, free host ports) with two workers, a 200-row chunk size and an empty review log, then the API's system tests over HTTP (`containers/api/tests/system`: the sample run, and real jobs: an idempotent request, a file over 25 MB, two jobs at once, a 3-chunk job), then Playwright in Chromium (the review flow on `p1_sample`; a CSV or one company turned into a run, reviewed and exported; a reload during a job; a failed job and Retry; a file over 25 MB), then checks the 3-chunk job's `merge.json` and runs the restart test (Redis restarted, workers killed mid-job); then removes that project and its volumes |

Two more checks, `worker` and `worker-image`, cover the job worker. [docs/testing.md](docs/testing.md#checks-for-the-job-worker) says what they do.

CI ([Tests workflow](.github/workflows/tests.yml)) runs affected unit checks on PR updates. Marking a draft PR ready runs integration tests, the real HTTP suite and a browser smoke test before merge.
Each run reports test counts and coverage and uploads its test reports.

### Test suite: MS3 and MS4

| | What | Tests |
|---|---|---|
| **MS3** (existing) | Unit and integration tests in every part: ingestion (normalization, schema mapping, versioning), matching (Splink training, borrowed and saved models, links and clusters), fusion (rules, confidence model, prediction service, output formats), evaluation (grading against the gold), ml-workflow (pipelines compile), API (every route on the sample run, Ruff, coverage), frontend (Vitest unit and component tests, type check, build). CI: `tests.yml` on every PR and push to `main` | 601 pytest (+3 that need a full MaDI-Bench clone), 165 Vitest |
| **MS4** (added) | Ruff lint and format checks in all Python parts, not only the API; a 50% coverage floor in every Python part (measured 62–98%); ESLint for the frontend; system tests on the app as Compose runs it, with their own CI job: pytest over HTTP to the API (the Lecture 21 tutorial's pattern: health, runs, review queue, a decision, the export; and the job flow: idempotency, the size limit, two jobs at once, a 3-chunk job, a Redis restart, a worker lost mid-job and Retry) and Playwright in the browser (health through `/api/`, accepting a value, downloading the CSV with provenance; the job flow from a CSV and from one company, a reload during a job, a failed job and Retry, the size limit); test counts and coverage on each CI run's summary page, with the JUnit and coverage reports uploaded; test documentation in [docs/testing.md](docs/testing.md) | 14 API system tests (pytest; 10 in an ordinary run and 4 restart tests that `check.sh` runs in three phases), 9 Playwright system tests; 326 worker tests |

Details per part, the coverage numbers and a manual test script are in [docs/testing.md](docs/testing.md).

The other scripts:

| Script | Purpose |
|---|---|
| `scripts/app.sh up` / `logs` / `down` | Start, follow, or stop the API, the review app, Redis and a worker; `up --no-build` starts the images that are already built ([Run the application](#run-the-application)) |
| `scripts/app.sh workers N` | Run N workers; each matching run needs about 8 GiB of memory ([worker README](containers/worker/README.md#run-it)) |
| `scripts/pipeline.sh run` | Run ingestion, matching, and fusion sequentially with matching's clusters, then start the API and app; record DVC outputs separately |
| `scripts/pipeline.sh ingest` / `match` | Rebuild one stage's image and rewrite `data/normalized` or `data/matching` |
| `scripts/pipeline.sh fusion [options]` | Run fusion alone with gold clusters by default into `data/runs/`; pass options after the command, e.g. `scripts/pipeline.sh fusion --method naive --split validation --clusters gold` (see the [fusion README](containers/fusion/README.md)) |
| `scripts/pipeline.sh eval fusion --run /data/runs/<run_id>` | Grade a run in Docker; writes `data/eval/<run_id>_validation.json` (`eval matching --membership ...` grades matching) |
| `scripts/pipeline.sh import-p1 [madi_dir]` | Import the stored P1 output ([Import the stored P1 fusion run](#import-the-stored-p1-fusion-run)) |
| `scripts/openapi.sh` | Refresh the OpenAPI snapshot and frontend types after API contract changes |
| `scripts/deploy.sh api` / `app` / `smoke` / `logs` / `url` / `grant` / `upload-run` | Deploy the API or the review app to Cloud Run, call the deployed API, show the API's request logs, print the API's URL (`url app`: the app's), let someone call the API when it is private, or copy a run to the runs bucket ([Deploy the API to Cloud Run](#deploy-the-api-to-cloud-run), [The review app](#the-review-app)) |
| `scripts/deploy.sh bench` / `pipelines` / `train` / `upload` / `local-check` / `pipeline-smoke` | Upload the benchmark files, build and push the pipeline images, run the training or upload pipeline on Agent Platform, rerun a cloud upload run locally, or check permissions with a one-step pipeline ([Run the pipelines on Agent Platform](#run-the-pipelines-on-agent-platform)) |
| `scripts/data.sh setup [remote]` | Install the pinned DVC as a uv tool (needs uv), run `dvc init` if needed, and optionally set the default remote |
| `scripts/data.sh record` | Check for missing shared data and incomplete fusion runs, then update `data/runs.dvc`; upload separately with `scripts/data.sh push` |
| `scripts/data.sh push` / `pull` / `status` | Upload, download, or compare DVC-tracked data with the default remote; fail with a hint when none is set |

For working on one part, open its development shell ([Develop inside a container](#develop-inside-a-container)). For local API startup without Docker, follow the [API README](containers/api/README.md).

After editing a README diagram, check GitHub's rendered preview in both light and dark mode. The diagram layouts depend on statement order and hand-wrapped labels, so a small wording change can move or overlap labels.

For new or changed Python functions, prefer type hints on parameters and return values, especially shared data structures. Keep DataFrame column and missing-value validation explicit. Python static type checking is not yet part of CI.

Claude reviews non-draft PRs for correctness, security, performance, Python type hints, and test integrity. Missing or imprecise type hints are advisory; demonstrated correctness or contract bugs can be blocking. Its performance pass is a static review, with findings tied to workload and evidence. The [reviewer guide](docs/pr-reviewer.md) explains the checks and how to request another review; a human review is still required before merging.

Authoring agents must follow the [PR review loop in AGENTS.md](AGENTS.md#pull-request-review-loop). The [reviewer guide](docs/pr-reviewer.md#review-until-convergence) explains completion criteria and pending cases.
