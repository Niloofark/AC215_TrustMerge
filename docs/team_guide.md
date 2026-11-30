# TrustMerge: Working Together

*A shared reference for our AC215 project, so the four of us stay on the same page.*
Draft from Niloofar, 13 October 2026, for us to go through together at our next meeting. Everything here is open to discussion; once we agree on something, we note it in `docs/decisions.md`.

---

## Why this guide

Our pipeline has four connected parts: data preparation, matching, fusion, and the app. Each part reads files that another part writes, so small differences (a column called `id` in one place and `record_id` in another, 8 attributes versus 9, Python 3.11 versus 3.12) can quietly break things late in the term. This guide collects the names, file formats and evaluation choices we share, so that each of us can work independently and everything still fits together.

If something here doesn't work for your part, please say so and we'll update it together. When we change a shared format, we update this guide and the examples in `docs/shared_formats/` in the same pull request, so the guide always matches the code.

## 1. Who is working on what

Each of us leads one part, and everyone helps, reviews and understands the whole project (the TF can ask any of us about any part).

| Part | Led by | Main pieces |
|---|---|---|
| Data ingestion and preparation (PyDI normalization), data versioning (DVC) | Andrew | `containers/ingestion`, `containers/preprocessing`, `data/raw/`, `data/normalized/` |
| Blocking and matching (Splink or PyDI) | Andrew (asked, 20 Oct) | `containers/matching`, `data/matching/` |
| Benchmark scoring (`tm-eval`) | Niloofar (from 20 Oct) | `containers/evaluation`, `data/eval/` |
| Fusion and the decision harness: rules, confidence, accuracy-coverage curves, thresholds, bootstrap, error analysis | Niloofar | `containers/fusion`, `data/runs/` |
| API, frontend, `docker-compose.yml`, `scripts/`, VM setup | Farzin | `containers/api`, `containers/frontend`, `data/reviews/` |

For our own container, each of us looks after its `Dockerfile`, `pyproject.toml`, `uv.lock`, `docker-shell.sh`, tests and README section.

## 2. Shared vocabulary

Using the same words keeps our code, slides and conversations consistent.

| Term | What we use |
|---|---|
| Project name | TrustMerge |
| Sources | `forbes`, `dbpedia`, `fullcontact` (always lowercase) |
| Target attributes (8, in this order) | `name`, `founded`, `country`, `city`, `industry`, `assets`, `revenue`, `keypeople` |
| Data splits | `validation`, `test` |
| Where clusters come from | `gold` (built from the benchmark's gold) or `pipeline` (from our matcher) |
| Fusion methods | `naive` (one rule for every attribute: prefer Forbes, then DBpedia, then FullContact) and `tuned` (the best rule per attribute, chosen on validation). MS3 adds `calibrated`, `jev`, `llm` |
| Published pipelines | `p1_human`, `p2_best_of_breed`, `p3_llm`, `p4_claude_code` |
| **Fusion decision** | What the fusion engine outputs for each value: `accept`, `review` or `unresolved` (`fusion_decisions.jsonl`) |
| **Review** | What a person does in the app: `accept`, `edit` or `unresolved` (`reviews.jsonl`) |
| Confidence | A number from 0 to 1; `confidence_type` is `agreement` in MS2, `calibrated` from MS3, and `jev` for Jev runs |

Two words are easy to mix up: a *fusion decision* comes from the engine and a *review* comes from a person. We also say "tuned" rather than "learned" for the rule baseline, since nothing is trained.

## 3. How each container is set up

```
containers/<name>/
  Dockerfile             python:3.12-slim-bookworm, with uv 0.12.13
  docker-shell.sh        builds the dev image, opens a shell with the repo at /repo and data/ at /data
  docker-entrypoint.sh   runs the default step, or the command passed in
  pyproject.toml         requires-python ">=3.12,<3.13", managed with uv
  uv.lock                committed to git
  src/<package>/         code
  tests/                 pytest and small fixtures
docs/                    team_guide.md, decisions.md, shared_formats/
data/                    not in git; versioned with DVC; mounted at /data
docker-compose.yml       with scripts/: one command runs everything
scripts/                 (`scripts/pipeline.sh run` for the whole pipeline, `scripts/app.sh up` for the app alone)
```

A few habits that keep the parts independent:

- We all use **Python 3.12**, since MaDI-Bench and PyDI need it.
- Containers share **files, not code**. The formats are described in section 5, with examples in `docs/shared_formats/`, and each container has a small test that checks its output against them.
- The one piece of code we all rely on is the **MaDI-Bench evaluation code** at the commit pinned in section 8 (installed or copied unchanged), so we all score the same way.
- Command-line tools take file paths as arguments, with `/data/...` as defaults, rather than hard-coded benchmark paths.
- Logs use Python `logging` with the format `%(asctime)s %(levelname)s %(name)s %(message)s`, written to the run folder and to the screen.

## 4. The `data/` folder

```
data/
  raw/madi/                    MaDI-Bench clone at the pinned commit (read only)
  normalized/<source>.csv      one prepared table per source
  normalized/sources.json      dates and other details for each source
  matching/pairs.csv           match probabilities for compared record pairs
  matching/membership.csv      which cluster each record belongs to
  runs/<run_id>/               one folder per fusion run, read by the app (files listed in 5.5)
  eval/<name>_<split>.json     benchmark scores for a fusion run or a membership file (tm-eval)
  reviews/<run_id>.jsonl       reviewer actions from the app
```

**Run IDs** look like `<YYYYMMDD-HHMM>_<method>_<split>_<clusters>`, for example `20261015-1430_tuned_validation_gold`. The fusion run creates the ID, and the evaluation and review files for that run reuse it. Every run folder also has a `manifest.json` that records which code and data versions produced it.

## 5. File formats we pass between parts

All CSV files are UTF-8 and comma-separated, with a header row; a missing value is an empty cell, and IDs are always strings.

### 5.1 Prepared source tables: `normalized/<source>.csv` (from data preparation)

| Column | Type | Note |
|---|---|---|
| `record_id` | text | the source's own ID: Forbes URL, DBpedia URI or `fullcontact_<n>` (unchanged from the benchmark) |
| `source` | text | `forbes`, `dbpedia` or `fullcontact` |
| one column per target attribute the source has | see section 6 | attributes a source doesn't have are simply left out |

### 5.2 Source details: `normalized/sources.json` (from data preparation)

```json
{"forbes": {"date_published": "2016-06-09", "coverage_start": "2013-01-01", "coverage_end": "2013-12-31", "trust": null}}
```

The coverage dates come from the benchmark metadata (`temporalCoverage`). `trust` holds an optional user preference (`null` means none).

### 5.3 Match probabilities: `matching/pairs.csv` (from matching)

Columns `record_id_l`, `record_id_r`, `match_probability` (a number from 0 to 1). It lists only the compared pairs, each pair once.

### 5.4 Clusters: `matching/membership.csv` (from matching)

Columns `record_id`, `source`, `cluster_id`. Every source record appears exactly once, and records without a match get their own cluster. This is the format the MaDI-Bench scorer expects, so `tm-eval` can use it directly.

### 5.5 Fusion results: `runs/<run_id>/` (from fusion, read by the app)

| File | Content |
|---|---|
| `candidates.csv` | one row per candidate value: `cluster_id`, `attribute`, `record_id`, `source`, `value`, `source_date`, `match_probability`, plus `raw_value`, `industry_mapping`, `weak` and `fusion_value` (industry labels mapped to GICS; see the fusion README) |
| `membership.csv`, `scores.json`, `run.json` | the clusters used, the benchmark scores by split, and the run description shown in the app (format in the API README) |
| `fused.csv` | `_id` (the cluster ID) and the 8 attributes in the order of section 2; one row per cluster, in the benchmark's submission format |
| `fusion_decisions.jsonl` | one fusion decision per cluster and attribute (format in `docs/shared_formats/fusion_decision.schema.json`) |
| `tuned_rules.json` | for the tuned method: the rule chosen for each attribute on validation, reused unchanged later |
| `rule_trials.csv` | experiment log: every rule tried for each attribute, with its validation accuracy |
| `metrics.json` | accuracy (overall and per attribute), oracle ceiling, unanimous share, thresholds for each tolerance, bootstrap intervals, error breakdown |
| `curve.csv` | accuracy-coverage curve: `threshold`, `accepted`, `coverage`, `accuracy`, `error_rate`, `error_ucb` |
| `cells.csv` | one row per graded gold cell, with the chosen value, whether it is correct, its confidence and its error category |
| `errors_by_attribute.csv` | error categories per attribute |
| `run.log`, `manifest.json` | the run log and the versions used |

### 5.6 `manifest.json` (in every run folder)

`run_id`, `created_utc`, `container`, `code_version`, `git_sha`, `madi_commit`, `gold_version`, `split`, `method`, `clusters`, `inputs` (file path with its sha256), `params`.

### 5.7 Benchmark scores: `eval/<name>_<split>.json` (from evaluation, `tm-eval`)

`tm-eval fusion --run <run folder>` writes `eval/<run_id>_<split>.json`: the run details (evaluation version, MaDI-Bench commit, fusion gold version, git commit, sha256 of the inputs) plus the scores from MaDI-Bench's `score_fusion` (`overall_accuracy_all_gold`, `overall_accuracy_evaluated`, `gold_coverage`, `attribute_cell_coverage`, `gold_cells_total`, `gold_cells_gradeable`, per-attribute accuracy) and whether the run's own `scores.json` agrees. `tm-eval matching --membership <file>` writes `eval/matching_<folder>_<split>.json` with pair precision, recall and F1 on the benchmark's labelled pairs, overall and per source pair. The test split needs `--final`, and a run is only graded on the split it was fused on (its `run.json`). Per-cell results stay in fusion's `cells.csv`.

From MS3, the JSON file also has a `cost` block for methods that call a model (Jev or an LLM): input and output tokens, cost in USD, and p50/p95 latency per 1,000 decisions, so we can compare methods on cost as well as accuracy.

The accept/review metrics (curves, thresholds, bootstrap) live in fusion's `metrics.json`, so each number is computed in one place. Fusion scores cells with the same MaDI-Bench code, and a test checks that its totals match `score_fusion` exactly.

### 5.8 Reviews: `reviews/<run_id>.jsonl` (from the app)

One reviewer action per line (format in `docs/shared_formats/review.schema.json`). We only append to this file, so the decision log stays complete.

## 6. How values are written (from the MaDI-Bench target schema)

| Attribute | Format | Example |
|---|---|---|
| `name` | text without legal suffixes (Inc, Ltd, AG, ...) | `Volkswagen Group` |
| `founded` | ISO date `YYYY-MM-DD` (scored on the year only) | `1937-01-01` |
| `country` | CLDR country name (`Country Name` or `Country Short Name` in `CLDR_Country_Taxonomy.csv`) | `United States`, `South Korea` |
| `city` | text | `Wolfsburg` |
| `industry` | GICS **Industry Name** level (`GICS_Industry_Taxonomy.csv`) | `Banks` |
| `assets`, `revenue` | whole number in US$, without scientific notation or separators | `446900000000` |
| `keypeople` | JSON list of names (founders, not current executives) | `["Ferdinand Porsche"]` |

The gold judges values that change over time (`assets`, `revenue`, `keypeople`) against **2016**, when the sources were published, not against today's values.

## 7. How we evaluate

- **Validation for choices, test once.** We pick rules and thresholds on validation only, and run the test set once, at the end (MS5), with everything frozen. The fusion tool helps with this: it refuses the test split unless it is given `--final` and a finished validation run.
- **Gold version:** MaDI-Bench fusion gold **v2**, where cells that no source can provide are left out and not graded.
- **Fusion accuracy** (comparable with the benchmark): correct graded cells divided by all graded gold cells (`overall_accuracy_all_gold`). A gold company we didn't produce counts as wrong.
- **How values are compared:** MaDI-Bench's `STRICT_RULES["companies"]`: names, countries and cities by matching tokens; industry exactly; founding year only; assets and revenue within 2%; key people as a set of names with accents ignored.
- **Automation rate (coverage):** the share of graded cells that are auto-accepted.
- **Error on accepted values:** the share of accepted cells that are wrong.
- **Tolerances:** 1% (our headline and the app default), plus 2% and 5%; users choose in the app.
- **Choosing the threshold:** the lowest confidence threshold where the one-sided 95% upper bound (Clopper-Pearson) on the error of accepted validation cells stays within the tolerance. We report the point estimate alongside. With 100 validation records, reaching 1% this way needs about 300 accepted values with no mistakes, so early 1% results may show very little automation, and that's expected.
- **Uncertainty:** 95% bootstrap intervals that resample whole gold records rather than single values, with 2,000 resamples and seed 0.
- **Oracle ceiling:** the share of graded cells where a correct value is among the candidates (the best any selector could do).
- **Unanimous share:** the share of graded cells where all candidates agree, an early estimate of how much could be auto-accepted.
- **Error categories** (checked in this order):
  - `cluster_error`: pipeline clusters only; the correct value is in the gold cluster but not in ours.
  - `unrecoverable`: no source record of the gold cluster has the value, raw or prepared.
  - `normalization`: the value is in a raw source but got lost or changed during preparation.
  - `wrong_candidate`: the correct value was among the candidates, but another one was chosen.
  - `empty_output`: no value was output.

  We call a chosen value "stale" when it differs from the 2016-era gold.
- We report fusion on **gold clusters** and on **pipeline clusters** separately, so matching errors and fusion errors are visible on their own.

## 8. Versions we pin

| Item | Version |
|---|---|
| MaDI-Bench | commit `062058d09c8abd97026e6d4e9908b433753f58d3` (9 Oct 2026) |
| Fusion gold | v2 |
| PyDI | the commit pinned in MaDI-Bench's `pyproject.toml` (`cd51e25`) |
| Python and base image | 3.12, `python:3.12-slim-bookworm` |
| uv | 0.12.13 |
| Jev (MS3) | OpenRouter `typesafe/jev-1.13-20260917` (a fixed version, never `latest`), unless we get direct TypeSafe access |
| Published scores (Companies, test, gold v2) | P1 60.47, P2 66.39, P3 75.74, P4 81.97 |

## 9. Keys and passwords

API keys live in a `.env` file at the repo root, which git ignores, and never in commits. Names we use: `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `TYPESAFE_API_KEY`, and `GOOGLE_APPLICATION_CREDENTIALS` (the path to a key file kept outside the repo). Containers read them from the environment.

## 10. Working with git

- `main` is protected. We work on branches named `<name>/<topic>` and merge through pull requests, with one teammate reviewing.
- On 20 October we create the `milestone2` branch from `main` and submit its full commit hash on Canvas by 10:00 PM ET.
- We commit `uv.lock`, and keep `data/`, `.env`, keys, `.venv`, `__pycache__`, `.pytest_cache` and `.DS_Store` out of git.

## 11. Still to decide together

1. Which GCP project and bucket we use, and who keeps the service-account key.
2. Which LLM provider and pinned model we use for schema matching and the MS3 LLM comparison, and our budget.
3. An internal "ready" date before 20 October, so we have time for a full end-to-end run.
4. Who presents which part, and who puts the slides together.
5. **Frontend framework.** Farzin's plan weighed Streamlit (quick, Python only) against React (closer to the course reference project and better for the MS4 review screens). The current app uses React; let's confirm we keep it.
6. **Upstream approach for MS2.** Farzin's plan suggests turning P1's `companies_workflow.ipynb` into a staged script rather than building from scratch, and committing the schema mapping so reruns need no OpenAI key. As a fallback, we version P1's stored outputs as clusters `v0` by Wednesday 15 October, so fusion and the app never wait on upstream.

## 12. Schedule and roadmap

This guide covers how the parts connect. The schedule lives in `docs/plan.md`; in short:

**MS2 week (13 to 20 October)**

| Day | Together we aim for |
|---|---|
| Mon 13 | Meeting: confirm this guide, the GCP project, the LLM provider and the frontend choice |
| Tue 14 | Ingestion and DVC remote working; evaluation scores P1's stored output and matches the published numbers; API running on sample files |
| Wed 15 | P1 rerun (or the `v0` fallback) produces `membership.csv`; fusion produces `fused.csv`; frontend screens on sample files |
| Thu 16 | Scores for P1 to P4 and our rules on validation; first error-analysis figures; app reading real files |
| Fri 17 to Sat 18 | README, architecture diagram, data versions, run commands, results table; `just` commands from a clean clone with `dvc pull`; screenshots |
| Sun 19 | Slides and a 15-minute dry run; each of us reads the other three parts |
| Mon 20 | Create the `milestone2` branch and submit the commit hash before 10 PM ET |

**After MS2**

| Milestone | Target | Focus |
|---|---|---|
| MS3 | 6 Nov (due 12 Nov) | Calibrated fusion with accept/review/unresolved, Jev and LLM comparisons, decision API with cost and latency monitoring |
| MS4 | 24 Nov (due 1 Dec) | Review app on real fusion decisions, export with provenance, first accuracy-coverage results on test, CI with GitHub Actions |
| MS5 | 7 Dec (due 11 Dec, showcase 10 Dec) | Retraining from simulated reviews, final evaluation with confidence intervals, deployment, video and blog post |
