# MS4 presentation outline

A 15-minute team presentation to our TF, followed by questions. Seven slides of about two minutes each, which leaves
a minute for changing speakers. The TF may ask any of us about any part, and "I didn't do that part" is not an
acceptable answer, so the second half of this file lists the questions we expect and who walks the others through
each one.

The job queue and Jev are in progress (MS4 phases B and C). The slides that mention them are marked, and the release
step cuts them from the slides if they did not merge. Numbers below come from the [README](../README.md) and the
[testing document](testing.md). Check each one against the repository before the slide is final.

| # | Slide | Presenter | Time |
|---|---|---|---|
| 1 | The problem, and what TrustMerge does | Niloofar | 2 min |
| 2 | How the system fits together | Farzin | 2 min |
| 3 | The review app and its API | Farzin | 2 min |
| 4 | Matching | Andrew | 2 min |
| 5 | Fusion, confidence and evaluation | Niloofar | 2 min |
| 6 | CI and tests | Andrew | 2 min |
| 7 | New in MS4, limits, and what comes next | Farzin | 2 min |

Niloofar presents 4 minutes, Farzin 6 and Andrew 4. Every slide is reviewed by all three of us.

## Slide 1: The problem, and what TrustMerge does (Niloofar, 2 min)

**On the slide:** one example company with three records (Forbes, DBpedia, FullContact) that disagree, and the
promise "accept a value only when we are 95% sure that at most 5% of accepted values are wrong".

**Say:**

- One company appears under different names in different systems, and the copies disagree.
- TrustMerge matches the records, fuses them into one record per company, and gives every value a confidence.
- Values above a threshold are accepted. A person reviews the rest, then exports the result with provenance.
- It uses the Companies task of MaDI-Bench: Forbes (2,000 records), DBpedia (10,085) and FullContact (1,931).
- The goal is to accept more values automatically while keeping the error of accepted values under a chosen limit.

**Open if asked:** [README overview](../README.md), [decisions 3 and 10](decisions.md).

## Slide 2: How the system fits together (Farzin, 2 min)

**On the slide:** the pipeline diagram and the review app diagram from the
[design document](design.md#2-solution-architecture), and the [data flow diagram](design.md#4-data-flow-diagram).

**Say:**

- Containers share files, not code. Ingestion, matching and fusion run to completion and exit. The API only reads the
  run folders they write.
- The reviewer's decisions go in an append-only log, so a run is never changed.
- `scripts/app.sh up` starts the API and the review app. `scripts/pipeline.sh run` runs the whole pipeline first.
- In MS3 the same containers run on Vertex AI pipelines, and the API and app run on Cloud Run.
- The patterns we use are in the [technical architecture](design.md#design-patterns): a repository for runs, an
  append-only log, a typed API contract.
- In progress: Redis and workers, so the app can start a run (slide 7).

**Open if asked:** `docker-compose.yml`, [`docs/shared_formats/`](shared_formats/), [design document, sections 2 to 4](design.md).

## Slide 3: The review app and its API (Farzin, 2 min)

**On the slide:** the three mockups next to the three built screens. Then a live demo, or the screenshots.

**Say:**

- The three screens, in order: Sources, Review uncertain cases, Export.
- Demo on the sample run: open the queue, least confident first. Accept one value, edit one, mark one unresolved.
  The counts change. Download the CSV with provenance and see the three statuses.
- The API has 13 endpoints. The frontend's types are generated from the API's OpenAPI file, and a test fails when
  they are out of date.
- nginx adds the API key on the server, so the browser never holds it.

**Open if asked:** `containers/frontend/src/pages/ReviewPage.tsx`, `containers/api/src/trustmerge_api/main.py`,
[API contract summary](design.md#6-api-contract-summary).

## Slide 4: Matching (Andrew, 2 min)

**On the slide:** the three stages (block, score, cluster) and the cluster recall figures.

**Say:**

- Splink on DuckDB, one unsupervised model per pair of sources. It never reads the labels.
- The three stages can be rerun one at a time: `block`, `score`, `cluster`.
- Each pair's trained model is saved and reused while its inputs are unchanged, so a run loads the three benchmark
  pairs instead of training them.
- Each cluster keeps one record per source. The share of true validation pairs that end up in one cluster rose from
  0.806 to 0.872, and fusion's accuracy on its clusters from 0.777 to 0.819.
- A new source is usually too small to train on, so its pairs borrow a model trained in the same run.
- In progress: a `merge` step that combines the matches of several chunks of one upload.

**Open if asked:** `containers/matching/cli.py` (`one_to_one`, `keep_one_record_per_source`, `build_clusters`),
[matching README](../containers/matching/README.md), [saved models write-up](evidence/ms4-matching-saved-models/README.md).

## Slide 5: Fusion, confidence and evaluation (Niloofar, 2 min)

**On the slide:** the table "model against clusters" from [The 5% promise](../README.md#the-5-promise), and the
results table from [Early results and next steps](../README.md#early-results-and-next-steps).

**Say:**

- Fusion picks one value per company and attribute. The tuned rules pick the best rule per attribute on validation.
- The confidence starts as the share of sources that agree. MS3 added a calibrated logistic regression on candidate
  features.
- The promise: accept a value only while the 95% upper bound on the error of accepted values stays at or under 5%.
- The MS2 matcher's model meets it: 135 values accepted, 2 wrong, bound 4.6%, threshold 0.957. The model trained on
  the current clusters does not yet: 108 accepted, 2 wrong, bound 5.7%. We say so plainly, and the limit stays at 5%.
- `tm-eval` grades runs and matching output with the benchmark's own scorer, on the validation split only. The test
  split runs once, at the end.
- On the gold clusters, fusion's accuracy is 0.873 over 614 graded values. On matching's clusters it is 0.775
  (MS2 numbers, before the three-stage matcher). 100 validation companies are too few to prove a 1% error rate.
- Proposed: the first test-set accuracy-coverage results move to MS5 ([decision 29](decisions.md)).

**Open if asked:** `containers/fusion/src/fusion_engine/` (`rules.py`, `features.py`, `calibrated.py`, `train.py`,
`agreement.py`), `containers/evaluation/src/trustmerge_eval/`, [Train the confidence model](../README.md#train-the-confidence-model).

## Slide 6: CI and tests (Andrew, 2 min)

**On the slide:** the test pyramid from [testing.md](testing.md#strategy), and a CI run's summary page, opened live in
GitHub.

**Say:**

- Every pull request and every push to `main` is linted (Ruff for Python, ESLint for the frontend), built and tested
  in GitHub Actions. One job per part, plus a system test job.
- Unit and integration tests in every part: 601 pytest and 165 Vitest tests from MS3, and the system tests added in
  MS4: 5 API tests over HTTP (the course tutorial's pattern) and 3 Playwright tests in Chromium.
- Every Python part fails below 50% line coverage (measured 62% to 99%). Each run's summary page shows the counts.
- `scripts/check.sh` runs the same checks locally and in CI, inside each part's development container.
- In progress: worker checks and system tests for the job flow.

**Open if asked:** `.github/workflows/tests.yml`, `scripts/check.sh`, [testing.md](testing.md).

## Slide 7: New in MS4, limits, and what comes next (Farzin, 2 min)

**On the slide:** the job sequence diagram from the
[design document](design.md#upload-a-csv-follow-the-job-review-the-run-in-progress), marked in progress if it has
not merged. Then a short list of limits.

**Say:**

- New in MS4: CI and tests, the design document, and (in progress) the job queue: upload a CSV or type one company,
  follow the job, review the new run.
- How it works: the API validates and queues; a worker runs the stages in chunks; the run is published by a rename.
  Several workers share an upload. We will report the measured speed-up.
- Limits: 25 MB, 20,000 rows and 50 columns per upload, about 8 GiB of memory per matching process, no link
  corrections, and Jev off until the team approves the key, the data and the budget.
- Next: MS5 has simulated reviewers, the final test evaluation with confidence intervals, and the demo.

**Open if asked:** [design document, section 5](design.md#5-sequence-diagram), the
[README's limitations](../README.md#limitations-of-milestone-4).

## Every member can answer

Each row is a question the TF could ask, the file to open for the answer, and who walks the other two through it
before the presentation. The owners are proposals from the team guide's split. We confirm them at the Tuesday
walkthrough. Everyone reads every file in this table once.

| Question | File to open | Walks the others through it |
|---|---|---|
| Why do containers share files and not code? | [`docs/team_guide.md`](team_guide.md) (section 3), [`docs/shared_formats/`](shared_formats/) | Farzin |
| How does a value get its confidence in the app? | `containers/api/src/trustmerge_api/runs.py`, [API README](../containers/api/README.md#how-confidence-works-in-ms2) | Farzin |
| What happens to a reviewer's decision, and why is the log append-only? | `containers/api/src/trustmerge_api/reviews.py` | Farzin |
| How does the browser reach the API without holding the key? | `containers/frontend/nginx.conf.template` | Farzin |
| How are the frontend's types kept in line with the API? | `containers/frontend/openapi.json`, `scripts/openapi.sh` | Farzin |
| How do we deploy to Cloud Run, and how do the Vertex AI pipelines run the containers? | `scripts/deploy.sh`, `containers/ml-workflow/` | Farzin |
| (In progress) What does the API do when the same upload request arrives twice? | the job endpoints in [`docs/design.md`](design.md#job-endpoints-in-progress) | Farzin |
| How does ingestion map columns, and why does a normal run never call Gemini? | `containers/ingestion/cli.py`, `data/normalized/schema_mapping.csv` | Andrew |
| How does matching keep one record per source in a cluster? | `containers/matching/cli.py` (`keep_one_record_per_source`) | Andrew |
| What is a saved model, and when is it reused or retrained? | `containers/matching/cli.py` (`--model-store`), [matching README](../containers/matching/README.md) | Andrew |
| How is data versioned? | `scripts/data.sh`, `data/runs.dvc`, `data/matching.dvc` | Andrew |
| What does CI run, and how do I run the same checks myself? | `.github/workflows/tests.yml`, `scripts/check.sh`, [`docs/testing.md`](testing.md) | Andrew |
| How is the 50% coverage floor enforced? | `scripts/check.sh` (`COVERAGE_FLOOR`) | Andrew |
| How does fusion choose a rule for each attribute? | `containers/fusion/src/fusion_engine/rules.py`, `baseline.py` | Niloofar |
| How is the calibrated confidence model trained and used? | `containers/fusion/src/fusion_engine/features.py`, `train.py`, `calibrated.py` | Niloofar |
| How is the 5% promise checked, and why does the current model miss it? | [The 5% promise](../README.md#the-5-promise), `containers/fusion/src/fusion_engine/agreement.py` (`error_upper_bound`) | Niloofar |
| How do we grade a run, and why only on validation? | `containers/evaluation/src/trustmerge_eval/fusion_eval.py`, [decision 9](decisions.md) | Niloofar |
| What does the benchmark's own scorer do, and how do we know ours agrees? | `containers/evaluation/`, `containers/fusion/tests/` | Niloofar |
| Why is the first test-set accuracy-coverage result proposed for MS5? | [decisions 9 and 29](decisions.md) | Niloofar |

The three of us also read the other two parts' READMEs. If a question is outside the table, say what you know, open
the file, and name who owns the part.
