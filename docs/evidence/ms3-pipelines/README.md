# Evidence: the pipelines on Agent Platform

The first cloud runs of both pipelines, on 10 November 2026, with the images of commit `4236b3310387`, and the
training pipeline rerun the same day on Andrew's three-stage matcher, with the images of commit `e5fafecb9d48`.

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

To be added (Agent Platform console and W&B):

| File | Shows |
|---|---|
| `training-pipeline.png` | Agent Platform › Pipelines: the run graph of `train-20261110-0242` |
| `training-job.png` | Agent Platform › Training › Custom jobs: the succeeded training job |
| `training-wandb.png` | The W&B run `97tplyki` |
| `training-model-folder.png` | The model folder in the Cloud Storage browser |
| `upload-pipeline-terminal.png` | Agent Platform › Pipelines: the run graph of `upload-20261110-024317-0d48` |
