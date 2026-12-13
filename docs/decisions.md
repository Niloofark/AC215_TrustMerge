# Decision log

What we have agreed on, newest first. "Proposed" means we still talk it through at the next meeting.

## 2026-12-13 (MS5 fusion and evaluation, proposed by Niloofar)

| # | Decision | Why |
|---|---|---|
| 34 | Jev's MS5 rules: Jev picks the value only for city, founded and industry; a value keeps Jev's confidence only where Jev and the tuned rules chose the same value, else 0. `--jev-raw` keeps the MS4 behaviour for comparison. The same rules apply to the general LLM | On the MS4 validation runs Jev was more accurate than the tuned rules only on those three attributes and clearly worse on names, and the two methods agreeing was the strongest sign of a right value ([ms5-jev](evidence/ms5-jev/README.md)). A threshold per attribute was rejected: too few values per attribute for a 5% bound |
| 35 | The validation gate (`fusion-gate`), option A: a retrained confidence model is deployed only if it is trained on validation with at least 100 companies and 600 graded values, has ECE at most 0.05, a Brier score at most the current model's + 0.005, auto-accepts at least as many values at 5% as the current model, and keeps the 5% bound if it has a threshold. A model with no 5% threshold may deploy | The course asks that only models meeting thresholds are deployed. Option B (block every model without a 5% threshold) would block every model today; a model with no threshold accepts nothing, so it cannot break the promise |
| 36 | The final method is chosen on validation by a rule fixed before the runs: the most values auto-accepted at the 5% bound, then the more accurate; if none, the calibrated model. The test split reports it and every other method. The validation results and the choice were committed (`006948f`) before any test run | Choosing on the test split would pick the luckiest method and leave nothing unseen to check it. Applied on 13 Dec: the vote was chosen and missed 5% on the test split ([ms5-final](evidence/ms5-final/README.md)) |
| 37 | A general LLM (Claude, `claude-sonnet-5-5`) answers Jev's exact questions for the comparison promised in MS1. Terminal runs only, on the public benchmark's records; the app and the worker do not call it | A fair comparison needs the same questions, values and reading of the answers. Keeping it out of the app keeps the data rule and the cost unchanged |
| 38 | After the test run, the Claude reader is not changed, although one test answer (a corrected second answer) was not fully read | Changing the method after seeing test results would make the test split no longer held out. The effect is 3 values sent to review; reading the last complete answer is left for later |

## 2026-12-02 (MS4 Jev, from Farzin)

| # | Decision | Why |
|---|---|---|
| 33 | Approve real company submissions and MaDI-Bench records for Jev matching and fusion through OpenRouter. Use Jev by default for eligible public forms. This replaces the synthetic-only limit in decision 31. | A visitor can run their own company against the benchmark. Keep the optional fictional example, worker-only key, existing job budget and human review of Jev results. |

## 2026-12-01 (MS4 demo, from Farzin)

| # | Decision | Why |
|---|---|---|
| 31 | Live Jev use is approved for [eligible demo data](jev.md#the-data-rule). Only the worker may read the pinned provider secret in the cloud. This updates decision 27. | A synthetic provider check passed. The API and browser do not need the key. The public rollout needs a server-side sample restriction before users can select Jev. |
| 32 | Quote a 30-day on-demand rollout for the four Google users with direct project access before provisioning. Use a private TrustMerge Pulumi state bucket and a project-owned encryption key. | The always-on worker, Redis and Filestore would incur charges while the demo is idle. See the [cost assumptions](ms4-public-rollout.md#proposed-on-demand-demo-and-30-day-cost). |

## 2026-11-29 (MS4 plan, from Farzin)

| # | Decision | Why |
|---|---|---|
| 22 | Jobs run on a queue: Redis and RQ (Redis Queue), with a separate worker container. Farzin approved this on 2026-11-29. A simpler worker that polls a folder was considered and rejected | This is a course project that has to show scalability. A queue with workers we can scale is the point |
| 23 | Large uploads run in chunks. An upload may be up to 25 MB (the preview's limit), 20,000 rows and 50 columns. Each chunk of 2,000 rows is matched as its own job. One reduce step merges the matches and runs fusion once | The largest benchmark source has 10,085 rows, and the Nov 10 upload design set the 20,000-row limit. Chunks let several workers share one upload |
| 24 | MS4 pull requests land on `main`, not on a feature branch. Every PR must leave `main` green and submittable | Nothing deploys from `main`: deploys are manual (`scripts/deploy.sh`). `tests.yml` already runs on every PR and push to `main`, and `milestone3` was cut from `main`. A feature branch would add one more merge and one more human review on the last day |
| 25 | A single typed-in company makes a new run: the three benchmark sources plus that company, through the same pipeline as an upload | It reuses the upload job flow: the same stages and the same run folder. The entry becomes a one-row CSV |
| 26 | Link corrections (splitting or moving matched records) are out of MS4. Value corrections ship. Link corrections go on the "next" slide | The API has no endpoint for confirming or splitting a match (see the [API README](../containers/api/README.md#endpoints)). |
| 27 | Jev runs only in the local worker. The app's key lives only in the worker; for terminal trials, the fusion dev shell also reads it from the git-ignored `.env`. Live calls stay off until Farzin approves the key, the data and the budget. The deployed Cloud Run API never gets the key and keeps jobs off | Keeps the Nov 9 rule "no live Jev calls from the deployed API". It changes only the local app |
| 28 | App runs go to `data/app_runs/`, which Git ignores and DVC does not track (`data/runs` stays the team's runs). Run IDs keep the existing upload form, `upload-<YYYYMMDD-HHMMSS>-<first 8 of job_id>` | The app's `isUploadRun` already labels runs with that form. Runs made by users do not mix with versioned team runs |
| 29 | The first test-set accuracy-coverage results move from MS4 to MS5. Agreed by Niloofar on 2026-11-30 | The team guide's MS4 line includes them, but decision 9 says the test set runs once, at the end, with the rules, model and threshold frozen |
| 30 | An agent builds the matching `merge` stage (MS4 part M), and Andrew reviews it. Before, the plan had Andrew build it or hand it to an agent | Andrew owns matching, so he reviews it and must be able to explain every line of it. The course says every member answers for every part |

## 2026-11-09 (proposed by Farzin)

| # | Decision | Why |
|---|---|---|
| 21 | Commit, push and open pull requests from the development shells: `.git` is writable, the dev images add Git and `gh` (Git's login for github.com), and each shell's home folder is the shared `trustmerge-devhome` volume. Claude Code is optional: the VS Code extension, installed in the container, is kept in that volume. Compose images get neither `gh` nor `/devhome` | Develop entirely in the container, including with Claude Code, with nothing set up on your computer. Replaces "commit from your computer". Trade-off: code in the shell can use your GitHub login and change `.git` settings and hooks that Git on your computer runs |
| 20 | Remove the optional Git hooks (`.githooks/`, `scripts/hooks-install.sh`) | CI runs the same `scripts/check.sh` on every PR push. The hooks were opt-in, needed Docker for each commit and push, and were one more thing to keep in sync |

## 2026-11-02 (proposed by Farzin)

| # | Decision | Why |
|---|---|---|
| 19 | Replace just with Bash scripts in `scripts/`: `app.sh`, `pipeline.sh`, `check.sh` (the CI checks, run in each part's development container), `openapi.sh`, `data.sh` and `hooks-install.sh`. Each part's `docker-shell.sh` opens its development container | Teammates need only Docker, Git and Bash; CI, the Git hooks and developers run the same checks |

## 2026-10-20 (matching and evaluation reassigned)

| # | Decision | Why |
|---|---|---|
| 18 | Niloofar takes evaluation: a `tm-eval` container that grades fusion runs (benchmark scorer, vendored unchanged) and matching output (pair F1 on the labelled pairs). Matching is asked of Andrew (to confirm) | Evaluation already lived inside fusion; matching follows on from ingestion's cleaned tables |

## 2026-10-14 (proposed by Niloofar)

| # | Decision | Why |
|---|---|---|
| 17 | Naive fusion uses the benchmark's anchor order (Forbes > DBpedia > FullContact) for every attribute. The benchmark's trust order (DBpedia > FullContact > Forbes, used for its silver standard and human baseline) is one of the orders tuned tries; it scores lower on validation (e.g. name 0.35 vs 0.97, revenue 0.39 vs 0.80) | Naive stays a fixed, untuned reference; we score against gold, not silver |

## 2026-10-13 (proposed by Niloofar, building on Farzin's plan of 2026-10-12)

| # | Decision | Why |
|---|---|---|
| 1 | Who leads what: Andrew data preparation and DVC; Niloofar fusion and the decision harness (confidence, curves, thresholds, bootstrap, error analysis); Farzin API, frontend, `docker-compose.yml`, `Makefile`, VM; blocking, matching and benchmark scoring (`tm-eval`) as in decision 18. Everyone reviews and understands all parts | Clear lead for each part, and no duplicated curve/bootstrap code |
| 2 | `tm-eval` (evaluation) reports the official benchmark scores; fusion computes accept/review metrics. Both use the pinned MaDI-Bench comparator; a test checks they agree | One scorer, no drift |
| 3 | 8 target attributes (`name, founded, country, city, industry, assets, revenue, keypeople`) | MaDI-Bench target schema; `id` is the identifier, not an attribute |
| 4 | `fused.csv` comes from the **tuned** rules; naive is reported as a comparison | Tuned rules are the MS2 fusion baseline |
| 5 | Fusion writes `fused.csv`, `candidates.csv`, `fusion_decisions.jsonl` per run in `data/runs/<run_id>/` (the app's run format) | The app reads fused.csv and candidates.csv and recomputes confidence itself; fusion_decisions.jsonl is kept for evaluation and audit |
| 6 | "Fusion decision" = engine output (`fusion_decisions.jsonl`); "review" = reviewer action in the app (`reviews.jsonl`) | Two different things had the same name |
| 7 | Matching hands over `membership.csv` + `pairs.csv` (Splink match probabilities) | Benchmark submission format; probabilities feed MS3 features |
| 8 | Data layout, run_id and file schemas as in `docs/team_guide.md`; shared formats as JSON Schemas in `docs/shared_formats/` | Containers do not import each other's code |
| 9 | MS2 evaluates our methods on **validation only**; test is run once at the end | Keep test untouched |
| 10 | Headline: share of values auto-accepted at **1%** error (also 2%, 5%), threshold chosen on validation with the 95% upper bound | TA asked for ~99% accuracy on accepted values |
| 11 | Bootstrap: B = 2000, seed 0, resample gold records | Values in a record are not independent |
| 12 | Error categories as in Farzin's plan (cluster error, unrecoverable, normalization, wrong candidate, empty output) + oracle ceiling + unanimous share | Shared vocabulary for the slides |
| 13 | Keep Jev (Pavlos's recommendation); direct access requested, fallback OpenRouter `typesafe/jev-1.13-20260917`. MS3 only | Core of the project's novelty |
| 14 | Python 3.12, `python:3.12-slim-bookworm`, uv, course container pattern (`docker-shell.sh`) | MaDI-Bench/PyDI need >= 3.12 |
| 15 | Splink for matching | TF suggestion; gives match probabilities |
| 16 | MS3 calibrated model: not started, out of MS2 scope | Scope |
