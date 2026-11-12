# Evidence: the pipelines on Agent Platform

The first cloud runs of both pipelines, on 10 November 2026, with the images of commit `4236b3310387`, and the
training pipeline rerun the same day on Andrew's three-stage matcher, with the images of commit `e5fafecb9d48`.
The sections below are the history of those first runs. The [screenshots](#screenshots) at the end are of a later run,
`train-20261111-051511`, whose model is the current `UPLOAD_MODEL`.

The W&B project is private to the team, so the links to its runs on this page need a sign-in; the screenshots show the
runs: [`training-wandb.png`](training-wandb.png) for `m41d6019`, and the images in
[`../ms3-wandb/`](../ms3-wandb) for the earlier runs. The teaching staff can be added to the project on request.

## Training pipeline: `train-20261110-0242`

Ingestion → Matching → Fusion (tuned, validation) → Features → Training, run with `scripts/deploy.sh train`.

- The Training step started the Vertex AI custom training job
  `trustmerge-fusion-train-20261110-0242_tuned_validation_pipeline__logreg-custom-job`, which succeeded.
- The job read the W&B key from Secret Manager and logged the run
  [`97tplyki`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/97tplyki) to the
  project `trustmerge`.
- It wrote the model folder `gs://trustmerge-models/20261110-0242_tuned_validation_pipeline__logreg/` (`model.joblib`,
  `model.json`, `metrics.json`, `tuned_rules.json`, coefficients, curves, out-of-fold predictions).
- The model matches the one trained locally from the same code on run `20261026-2241_tuned_validation_pipeline`: 992
  labelled candidates, frozen threshold 0.957, 135 values auto-accepted at 5% error, ECE 0.029. These are out-of-fold
  scores on the benchmark's validation companies (gold `validation_set.xml`), the same companies the threshold was
  frozen and the rules tuned on: validation results, not held-out ones.

## Training pipeline on the three-stage matcher: `train-20261110-190909`

The same pipeline after PR #33 (Andrew's three-stage matcher) and PR #34 (`--bench` for the training job).

- Matching's label check (validation labels, not used to match): 295 of the 335 true validation pairs in one cluster
  (0.881) and 9 labelled non-matches in one cluster, the same numbers as the DVC copy of `data/matching/` at the time (commit `57f9e45`).
- The training job logged the W&B run
  [`i2hfxrib`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/i2hfxrib) and
  wrote `gs://trustmerge-models/20261110-190909_tuned_validation_pipeline__logreg/`, now with the benchmark's value
  checks in `schema/`.
- 1,113 labelled candidates (92 companies, 614 graded values), fusion accuracy 0.764, ECE 0.034. No threshold meets
  1%, 2% or 5%: the lowest upper bound on the error is 9.4%, at threshold 0.907 (203 values accepted, 12 wrong).
  The model of `train-20261110-0242` reached 4.6% (135 accepted, 2 wrong).

To find the cause, fusion and training were rerun locally with the same code on three sets of clusters:

| Clusters | Labelled candidates | Fusion accuracy | Lowest error bound |
|---|---|---|---|
| As in the cloud run (cutoff 0.001) | 1,113 | 0.764 | 9.4% (203 accepted, 12 wrong), identical to the cloud run |
| Cutoff 0.01 | 1,006 | 0.770 | 5.7% (157 accepted, 4 wrong) |
| Andrew's own clusters (his branch, PyDI's tie order on a Mac) | 1,225 | 0.777 | 6.4% (118 accepted, 3 wrong) |

Neither the lower cutoff nor the tie-break explains the drop alone; it comes with the three-stage matcher as a whole.
A cause was found afterwards in the cluster step, which chained different companies through weak links. Keeping
each cluster to one record per source raises fusion's accuracy from 0.764 to 0.819 and lowers the model's bound to
5.7%, still above 5% ([evidence](../ms3-matching-one-per-source/README.md)).
`UPLOAD_MODEL` pointed at this model until the training pipeline ran again with the rule (`train-20261111-051511`,
[evidence](../ms3-matching-one-per-source/README.md#cloud-retrain-train-20261111-051511)). Upload runs are scored by a
model trained on the clusters they get; until a model meets 5% again, they accept nothing and every value goes to
review.

## Upload pipeline: `upload-20261110-024317-0d48`

Ingestion → Matching → Fusion (calibrated), run from the terminal with
`scripts/deploy.sh upload docs/evidence/ms3-pipelines/sample_upload.csv sample_upload docs/evidence/ms3-pipelines/sample_upload_mapping.csv`.

- The new source: [`sample_upload.csv`](sample_upload.csv), ten companies in its own column names (six benchmark
  companies written differently, four that are in no source; sample values, not checked), with its confirmed
  mapping [`sample_upload_mapping.csv`](sample_upload_mapping.csv).
- Matching trained the three benchmark pairs as usual; the new source's three pairs were too small to train, so they
  borrowed trained models (`dbpedia__fullcontact` or `dbpedia__forbes`).
- The run landed in `gs://trustmerge-data/runs/upload-20261110-024317-0d48/`, and the deployed API lists it with four
  sources (`curl https://trustmerge-app-587577989771.us-central1.run.app/api/runs`, through the review app, whose
  nginx adds the API key; a call straight to the API at `trustmerge-api-587577989771.us-central1.run.app` now needs
  the header `X-API-Key`, and `/api/health` needs none).
- Rerunning the three steps locally with the same images and inputs gives an identical `fused.csv`, 11,169 rows
  ([`local-check.txt`](local-check.txt)).
- In a local dry run of the same input, all six benchmark companies joined the right company. One made-up company,
  Pinecrest Energy Holdings, was linked into an existing group of energy companies that matching already merges
  wrongly without it: borrowed weights can still give false links, which is why the reviewer sees each value's
  source.

## Screenshots

These are of `train-20261111-051511`, the training pipeline run whose model is the current `UPLOAD_MODEL` (W&B run
[`m41d6019`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/m41d6019)), and of
the runs list. The runs described above are in the list too.

![Agent Platform Pipelines: the run graph of train-20261111-051511, with Ingestion, Matching, Fusion, Features and Training all completed](training-pipeline.png)

*Agent Platform › Pipelines: the run graph of `train-20261111-051511`. 5 of 5 steps completed in 25 min 15 s, as
`tm-train` in `us-central1`.*

![Agent Platform Training, custom jobs: the finished training job of train-20261111-051511](training-job.png)

*Agent Platform › Training › Custom jobs: the Training step's job,
`trustmerge-fusion-train-20261111-051511_tuned_validation_pipeline__logreg-custom-job`, finished in 1 min 1 s. The other
rows are the pipeline's container steps, which run as custom jobs too, and at the bottom the job of
`train-20261110-190909`.*

![Cloud Storage browser: the model folder 20261111-051511_tuned_validation_pipeline__logreg in the bucket trustmerge-models](training-model-folder.png)

*Cloud Storage › `trustmerge-models`: the model folder
`gs://trustmerge-models/20261111-051511_tuned_validation_pipeline__logreg/`, with the model (`model.joblib`,
`model.json`), `metrics.json`, the coefficients, the curves, the out-of-fold predictions, `tuned_rules.json` and
`schema/`. The folders of the earlier runs are in the tree on the left.*

![W&B Forge: the run 20261111-051511_tuned_validation_pipeline__logreg, Charts tab, with the model weights and the out-of-fold reliability chart](training-wandb.png)

*W&B (CoreWeave Forge): the run `20261111-051511_tuned_validation_pipeline__logreg` (`m41d6019`), finished, on its
Charts tab: the model's weights (top 20) and the out-of-fold reliability chart.*

![Agent Platform Pipelines, Runs: six runs, all succeeded](pipeline-runs.png)

*Agent Platform › Pipelines › Runs: all six runs succeeded: `train-20261111-051511` (25 min 15 s),
`train-20261110-190909` (21 min 11 s), `upload-20261110-024317-0d48` (13 min 19 s), `train-20261110-0242`
(24 min 35 s) and two smoke runs, `trustmerge-smoke-20261110023830` and `trustmerge-smoke-20261110022802`.*

![Agent Platform Pipelines: the run graph of upload-20261110-024317-0d48, with Ingestion, Matching and Fusion completed](upload-pipeline-terminal.png)

*Agent Platform › Pipelines: the upload run `upload-20261110-024317-0d48`, started from the terminal: Ingestion,
Matching and Fusion completed (3/3 steps, 13 min 19 s), run as `tm-train`, with the labels `tm_pipeline: upload`,
`tm_source: sample_upload` and `tm_started_from: terminal`, and its parameters `run_id`, `source_name` and
`started_from`.*
