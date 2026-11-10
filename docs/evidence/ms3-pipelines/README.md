# Evidence: the pipelines on Agent Platform

The first cloud runs of both pipelines, on 10 November 2026, with the images of commit `4236b3310387`.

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

## Upload pipeline: `upload-20261110-024317-0d48`

Ingestion → Matching → Fusion (calibrated), run from the terminal with
`scripts/deploy.sh upload docs/evidence/ms3-pipelines/sample_upload.csv sample_upload docs/evidence/ms3-pipelines/sample_upload_mapping.csv`.

- The new source: [`sample_upload.csv`](sample_upload.csv), ten companies in its own column names (six benchmark
  companies written differently, four that are in no source; sample values, not checked), with its confirmed
  mapping [`sample_upload_mapping.csv`](sample_upload_mapping.csv).
- Matching trained the three benchmark pairs as usual; the new source's three pairs were too small to train, so they
  borrowed trained models (`dbpedia__fullcontact` or `dbpedia__forbes`).
- The run landed in `gs://trustmerge-data/runs/upload-20261110-024317-0d48/`, and the deployed API lists it with four
  sources (`curl https://trustmerge-api-587577989771.us-central1.run.app/api/runs`).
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
