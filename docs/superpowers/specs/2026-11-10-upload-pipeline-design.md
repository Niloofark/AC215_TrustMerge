# Two Agent Platform pipelines: add a source from the app, and train the confidence model in the cloud

Date: 2026-11-10. Deadline: MS3, Thursday 2026-11-12, 10 PM ET.
Owner: Farzin (API, app, and the Agent Platform pipelines, which Farzin took over from Andrew).

How to read the marks:
- **Claude's call**: decided by Claude, not discussed with Farzin. Check these while reading.
- **Reported**: another Claude session (-ad) said Farzin decided it; Farzin has not said it to this session.
  Approving this document confirms it.
- Everything else under "decided" is Farzin's, with the date.

## At a glance

| | Upload pipeline | Training pipeline |
|---|---|---|
| Started from | the app (CSV upload or pasted excerpt), or the terminal | the terminal |
| Sources | the three benchmark sources + one new source | the three benchmark sources |
| Steps | ingestion, matching, fusion (calibrated) | ingestion, matching, fusion (tuned), features, train |
| Result | a new run in `gs://trustmerge-data/runs/`, opened for review | a model folder in `gs://trustmerge-models/`, a W&B run |
| MS3 item | automated ML pipeline on Agent Platform | serverless training on Vertex AI, logged in W&B |

Code touched: a new `containers/ml-workflow/`; small changes in ingestion, matching (Andrew's) and fusion
(Niloofar's); new API endpoints; the app's "Upload sources" page; `scripts/deploy.sh`; one owner script.

## Why

TrustMerge fuses company records from several sources and lets a reviewer check the uncertain values. Today the
sources are fixed (Forbes, DBpedia, FullContact) and the pipeline runs on a laptop; the app's first step,
"Upload sources", only previews how a CSV's columns would map to our schema. Farzin wants the app to take new
company data and give back a reviewable result: someone adds a source, the whole pipeline runs in the cloud, and a
few minutes later a new run opens for review.

MS3 also asks for two things nobody else on the team covers: an automated ML pipeline on Vertex AI Pipelines
(Agent Platform), and a serverless training run on Vertex AI logged in W&B. This work delivers both, as two
pipelines built from the same container steps.

## What it does

### 1. The upload pipeline (started from the app)

Two ways in, one pipeline:

1. **Upload a CSV** of companies. The app shows the CSV's columns and how they map to our schema (the existing
   preview). The person can change which attribute each column maps to, names the source and starts the run. The
   pipeline uses exactly the mapping they confirmed.
2. **Paste an excerpt** (a paragraph from an article, a company page, a filing). Gemini extracts every company it
   mentions into our attributes (name, founded, country, city, industry, assets, revenue, key people). The app shows
   the extracted rows, with the sentence each value came from, and the person fixes or deletes rows before
   starting the run. Nothing runs until they confirm (Farzin agreed, 2026-11-10).

Either way the result is one new source table. The pipeline then runs in the cloud on the three existing sources
plus the new one:

- **Ingestion**: normalizes every source with a mapping file. The three existing sources use the saved mapping;
  the new source uses the mapping the person confirmed in the app; a pasted source is already in our attributes,
  so its mapping is the identity. Gemini maps a source only when it arrives with no mapping at all (a run started
  from the terminal), and the mapping it produced is saved in the work folder. **Claude's call, and it narrows
  something Farzin said** (2026-11-10: the mapping "can have a Gemini call"): with Gemini mapping every upload, the
  person would see one mapping in the preview and the pipeline could use another, and the same input could give
  two different runs.
- **Matching**: trains one model per pair of sources and clusters the records into companies. A pair that is too
  small to train (most pastes) borrows a model trained in the same run; see "Matching when a pair of sources
  can't be trained" below.
- **Fusion**: the calibrated method with the model folder named in the pipeline's settings, on matching's
  clusters, validation split, so the run also gets benchmark scores. The model and tuned rules are used as they
  are (not retrained on the new source). **Claude's call.** A new source is unknown to both, and that does not
  make it count for less everywhere: the rules that rank sources (name, city, assets, revenue) put it last, but
  founded (earliest wins), key people (union), country and industry (votes) count it fully, and its agreement with
  other sources feeds the model's agreement features, so it can lift existing values over the auto-accept
  threshold. That only affects the run it creates (no other run changes), and the reviewer sees every value's
  sources. Weighting it down everywhere would mean changing Niloofar's fusion rules and is left out.

The run lands next to the existing runs (`gs://trustmerge-data/runs/<run_id>/`), so the app lists it and the
reviewer opens it like any other run. The app shows the run's progress while it runs (queued, ingestion, matching,
fusion, done or failed). Each upload or paste makes a new run; existing data and runs are never changed (Farzin
agreed). An upload can be a new, fourth source or a newer copy of an existing one: a source named like an existing
one (`forbes`) replaces that source in this run, any other name adds a source (Farzin: "yes to all"). A pasted
excerpt always adds a source, since a few pasted rows can't stand in for a whole source. **Claude's call.**

Runs started from the app are marked as such in `run.json` (with the added source's name), labelled in the run
picker, and never become the run the app opens by default: today the app opens the newest non-sample run, so
without this any visitor's upload would become the first thing everyone sees, the teaching staff included. The
person who started a run is taken straight to it when it finishes. **Claude's call.**

Everything added from the app is public, like the rest of the demo: anyone with the URL can open the run and see
the uploaded or pasted values. The upload page says so before the run starts ("Runs are public. Don't add private
data."). App-started runs and their work folders are deleted after 30 days by a bucket rule, so anonymous uploads
don't pile up in the bucket and the run picker; they are not recorded in DVC. **Claude's call.**

### 2. The training pipeline (started from the terminal). **Reported.**

It trains the confidence model in the cloud and logs the training in W&B. It runs on the three benchmark sources
only (no uploaded source), and is started from the terminal, not from the app.

- **Steps**: ingestion, matching, then two fusion steps on the fusion image: `fusion-run --method tuned --split
  validation` (writes the run, with `cells.csv` and `candidates.csv`) and `fusion-features` (writes
  `features.csv`). The pipeline produces its run itself, because the run folders in the bucket hold only the files
  the API reads. **Claude's call** (the alternative, uploading a full run folder by hand, is not reproducible).
- **Training is a Vertex AI custom training job**, as in the course's `ml-workflow`: the last pipeline step is a
  small Python component that starts the job and waits for it, so the training shows under Agent Platform >
  Training as a serverless training run, separate from the pipeline steps. The course packages its trainer as a
  Python package for a prebuilt TensorFlow image (`CustomPythonPackageTrainingJob`); here the job runs the fusion
  image itself (`CustomContainerTrainingJob`, command `fusion-train --wandb`), as `tm-train`, reading
  `features.csv` through the job's own `/gcs/` mount. **Claude's call**: our trainer lives in the fusion image, and
  packaging it a second time would give the cloud a different copy of the code (an anti-goal).
- **Output**: the model folder in `gs://trustmerge-models/<model_version>/`, like the existing
  `20261026-2241_tuned_validation_pipeline__logreg/`. The upload pipeline keeps using the model folder named in
  its settings; switching to a newly trained one is a deliberate settings change, never automatic. **Claude's
  call.** (PR #35 made that change: `20261110-190909_tuned_validation_pipeline__logreg`.)
- **W&B**: live logging to Niloofar's W&B project with her key, kept in Secret Manager as `wandb-api-key`
  (**Reported** as Farzin's choice over offline-then-sync and over his own account). The training step reads the
  secret's latest version when it runs, so changing the key needs no rebuild. The key is never a pipeline
  parameter (parameters show in the console) and is never logged. `WANDB_DIR` is a local folder, not the bucket
  mount.

## Goals

- Upload or paste in the app, a reviewable run a few minutes later, without touching a terminal.
- The cloud run gives the same result as the same steps run locally on the same input folder, and this is
  checked once (see "Done when"). No step calls Gemini when the source comes with a mapping, so runs repeat.
- Both pipelines are real Agent Platform (Vertex AI) pipelines built from the existing container images, so they
  are also the MS3 pipeline and training deliverables, with screenshots of a run of each.
- Open to anyone with the API's URL, like the rest of the demo (Farzin, 2026-11-10: "yes it's ok").

## Non-goals

- Retraining the confidence model or re-tuning the rules on an uploaded source (needs gold answers for its
  companies). The training pipeline trains on the benchmark sources only.
- Changing the served data: no run is edited, no source file outside the run's own folder is written.
- Accounts or sign-in; editing a run after it is made; deleting runs from the app.
- Deploying the React app (Farzin, 2026-11-10: keep it local; superseded on 2026-11-11, when the app was deployed to
  Cloud Run with `scripts/deploy.sh app`). Only the API runs on Cloud Run; the app runs
  locally, pointed at the Cloud Run API through a configurable proxy target (today nginx forwards `/api/` to the
  Compose service `api:9000`). Deploying the app can come in a later milestone.
- `/predict` (one record, online): designed separately (`docs/superpowers/specs/2026-11-09-predict-design.md` on
  branch `farzingkh/ms3-predict`), postponed by Farzin in favour of this.

## Anti-goals

- A public page that can run up an unbounded bill: every run costs several minutes of compute, and every
  extraction a Gemini call.
- Extracted values the person never saw going into a run (no paste reaches the pipeline unconfirmed).
- A cloud pipeline whose code differs from the local one (the containers stay the single implementation).
- A pasted company silently merged into the wrong existing company with nothing in the run saying how it was
  matched.
- The W&B key visible anywhere: in a pipeline parameter, a log line, an image or the repo.
- A run that never ends and blocks every later run, or a limit that resets whenever the API restarts.
- Someone adding private data without having been told the result is public.

## Constraints

- **Containers share files, not code** (team guide). The pipelines run the existing ingestion, matching and fusion
  images; the API starts the upload pipeline and reads its result files, and imports none of their code.
- Project `trustmerge`, region `us-central1`. Buckets: `gs://trustmerge-data` (runs, uploads, pipeline work
  folders), `gs://trustmerge-models` (model folders). Service accounts: `tm-run` runs the API, `tm-train` runs the
  pipelines (Vertex AI, read and write both buckets, logs, read the W&B secret). Images in
  `us-central1-docker.pkg.dev/trustmerge/trustmerge`.
- Gemini on Vertex AI (ingestion already uses `gemini-2.5-pro` through PyDI's `LLMBasedSchemaMatcher`).
- Python 3.12; Docker only on the developer's machine; images built for linux/amd64 and tagged with the commit.
- Several Claude sessions share this repo and its local Docker tags: build only under explicit registry tags.
- Matching is Andrew's container and fusion is Niloofar's; the changes to them below go through the normal PR
  review.

## How it works (decided)

### The pipelines

Both are KFP v2 pipelines in `containers/ml-workflow/`, laid out like the course standard, the `src/workflow`
folder of `dlops-io/ml-workflow` (Farzin, 2026-11-10: "this is course standard for ml workflow"), which the
teaching staff know:

- `cli.py`: the container components and the pipelines, and one flag per step that compiles and submits that step
  as a one-step pipeline (`--ingestion`, `--matching`, `--fusion`, `--features`, `--training`), plus
  `--upload_pipeline` and `--training_pipeline` for the whole runs, as the course's `--data_collector`, ...,
  `--pipeline`. Each compiles to a YAML file and submits it with
  `aip.PipelineJob(display_name=..., template_path=..., pipeline_root="gs://trustmerge-data/pipeline_root",
  enable_caching=False)` and `run(service_account=tm-train)`.
- `model.py`: the Python component (`@dsl.component`, a plain Python base image with `google-cloud-aiplatform`)
  that starts the custom training job, as the course's `model_training`.
- `Dockerfile`, `docker-shell.sh` (sets `GCP_PROJECT`, `GCS_BUCKET_NAME`, `GCS_SERVICE_ACCOUNT`, `GCP_REGION`,
  mounts the key read-only), `docker-entrypoint.sh` (activates gcloud and opens a shell), `pyproject.toml`
  (`kfp>=2.14.6`, `google-cloud-aiplatform>=1.120.0`, as the course).

Two kinds of steps, as in the course: **container components** for ingestion, matching and the two fusion steps
(`dsl.ContainerSpec(image=..., command=[], args=[...])`, so the image's entrypoint runs; each named with
`.set_display_name()`), and the **Python component** that starts training. Vertex AI is now named Gemini
Enterprise Agent Platform; the API and SDKs are unchanged.

Where this repo differs from the course, on purpose (**Claude's call**): the images are in the project's
Artifact Registry, not Docker Hub, and are named by commit tag; they are built and pushed by `scripts/deploy.sh`
(one place for all images, with the commit tag) instead of a `docker-build-push.sh` in each container; and there
is no model-deploy step to a Vertex AI endpoint, because the model is served by the API reading its model folder.

The steps pass files, not KFP artifacts, so KFP sees no dependency between them: the order is set explicitly
(`.after()`), and caching is off, since a cached step writes nothing. Each step reads and writes files in a
per-run work folder in the data bucket, through the Cloud Storage mount Vertex AI gives containers
(`/gcs/<bucket>/...`):

```
gs://trustmerge-data/pipeline/<pipeline_run_id>/
    input/data/<source>.csv (+ <source>_metadata.json)   the three existing sources (+ the new one)
    normalized/                                          ingestion's output
    matching/                                            matching's output
gs://trustmerge-data/bench/                              benchmark files fusion and ingestion read (2.4 MB, uploaded once)
gs://trustmerge-data/runs/<run_id>/                      fusion's run folder: the app sees it here
gs://trustmerge-models/<model_version>/                  the training pipeline's model folder
```

Each pipeline is compiled from code and the compiled YAML is uploaded to the bucket
(`gs://trustmerge-data/pipeline/templates/<commit>.yaml`). The API submits an upload run from that YAML
(`PipelineJob(template_path="gs://...")`, the same call `cli.py` makes), so it imports none of the pipeline's
code. The compiled YAML names
its three images by commit tag, and the deployed API names the YAML it submits in a setting written by the deploy
script, so the API, the pipeline and the images always come from one commit. Runs use `tm-train` as their service
account and start on demand (no schedule). Every run has a time limit (a setting, starting at 60 minutes): past
it the run is cancelled and reported as failed. `containers/ml-workflow/cli.py` builds nothing itself; a script
(**Claude's call**: `scripts/deploy.sh`, which already deploys the API) builds and pushes the three images, compiles
and uploads the pipelines, uploads the benchmark files once, and can submit a run of either pipeline from the
terminal, so both can be tested without the app.

### Container changes

**Ingestion.** Input and output folders and the mapping file's path as arguments (today they are fixed paths).
It maps with Gemini only a source the mapping file does not cover, and writes the mapping it used to the output
folder.

**Fusion.**
- It must accept a source it has never seen. Today it reads only the three sources named in its config
  (`candidates.load_normalized` loops over `SOURCES`), so a fourth source is silently dropped; it must read every
  source table in the normalized folder. The model's one-hot encoder already ignores unknown sources, and the
  tuned rules put an unknown source last where they rank sources.
- Its `run.json` records that the run came from the app and which source was added. `--run-id` exists already.
- The training step reads the W&B key from Secret Manager when it runs (see the training pipeline above).

**Matching when a pair of sources can't be trained** (Farzin, 2026-11-10: asked for the design to be updated with
this after reading the review's findings). Matching trains one unsupervised Fellegi-Sunter model (Splink 4.0.17)
per pair of sources, from record pairs with exactly the same name. A pasted excerpt or small CSV gives too few
such pairs: with none Splink stops with an error, with a few it trains on noise without complaint. A separate
reviewer checked the first version of this design against Splink's code, with experiments on the saved models;
what follows includes its corrections. Matching already takes its folders and its cutoff as arguments.

- **Decide after training, one rule for every pair.** A pair counts as trained only if Splink raised no error,
  both training passes saw at least a minimum number of pairs (a command-line setting, default 100; the existing
  small-fixture tests pass 0), and no comparison level was left untrained. The rule does not need to know which
  source is new, so it also covers a small upload that replaces an existing source.
- **Otherwise borrow a whole model** (both the "same company" and the "different companies" weights) from a pair
  trained in the same run, chosen by how many of the new pair's shared columns it compares, then by name. A
  column the new source lacks is added empty, which counts as no evidence. Trained pairs run first, borrowing
  pairs second. If no pair in the run could be trained, matching fails with a clear message.
  Re-learning the "different companies" weights on a tiny table was dropped: Splink then uses every pair, true
  matches included, which squeezed the scores of right and wrong links together.
- **Starting chance** (how likely two random records are the same company): the share of new records expected in
  the other source, divided by the larger table's size, with the share set to 1 (a setting). **Claude's call.**
  It is an upper bound, which is one reason for the next point.
- **Borrowed pairs get their own, stricter cutoff** (a setting, starting at 0.5; trained pairs keep 0.01). With the
  normal cutoff, 3 to 5 of 5 made-up companies linked to real ones ("Blue Harbor Bank" to Bank of America). At 0.5
  the made-up ones (0.06 to 0.37) stayed out and the right links (0.62 to 0.999) stayed in. That is one sample of
  20 records, and one wrong link scored 0.97, so some false links will get through.
- **A borrowed link never puts two records of one source into the same company.** Links from trained pairs are
  joined into companies exactly as today; borrowed links are then added strongest first, and one that would break
  this rule is dropped and counted. So a new record can join an existing company, but it cannot glue two existing
  companies together when that would give the company two Forbes (or two DBpedia) records. **Claude's call.**
- **Recorded per pair** in matching's output: trained or borrowed, the model borrowed, both pair counts, the
  starting chance and the cutoff. The run carries this, so a reviewer can see the new source was matched with
  borrowed weights.
- **Pairs that train behave exactly as today**: the existing pairs' rows in `pairs.csv` are identical to a run
  without the new source.

Known effects, accepted: a false link puts the new source's values into an existing company's record in that run
(the reviewer sees each value's source); a new record can still join two existing single-record companies from
different sources into one; a company found in four sources is a case the confidence model never saw in training; the borrowed
model's scores feed fusion's match-probability features for any company a new record joins.

### API (new endpoints; the API stays the only thing the app talks to)

- `POST /api/sources/extract`: pasted text in, extracted rows out (Gemini with a JSON schema of our attributes;
  each value with the sentence it came from). Nothing is saved.
- `POST /api/pipeline-runs`: a CSV file with its confirmed mapping, or confirmed rows from an extraction, plus the
  source name. It checks the input before anything starts: the source has rows (at most 20,000; the largest
  existing source has 10,085) and a column mapped to the company name; its name is letters, digits and single
  underscores, is not `schema_mapping` and has no `__`; record IDs get the source name as a prefix so they can't
  collide with another source's. Then it writes the source and its mapping to a new work folder, copies in the
  three existing sources, submits the pipeline and returns its ID.
- `GET /api/pipeline-runs/{id}`: state (queued, running with the current step, succeeded with the new `run_id`,
  failed with a short reason). The app polls it.
- The run list tells app-started runs apart (from `run.json`), so the app can label them and keep them out of the
  default.

### App

On the "Upload sources" page: in the existing preview, a choice of attribute per column; the notice that runs are
public; a "Run the pipeline with this source" button; a "Paste an excerpt" tab with the confirmation table; and a
progress panel that opens the new run when it is done. The run
picker labels app-started runs; the default run ignores them.

### Limits on the public API (Claude's call)

One pipeline run at a time (a second request gets a clear "a run is in progress" answer); at most 10 runs a day;
uploads up to 25 MB (the existing preview limit) and 20,000 rows; pastes up to 20,000 characters. The limits are
settings.

The two run limits are counted from Agent Platform's own list of this pipeline's runs, not from the API's memory:
the API scales to zero and restarts, and a counter in memory would reset each time. With the time limit on every
run, a stuck run can't hold the "one at a time" slot for more than an hour. Extractions are capped per hour in
memory only, which is enough because one costs well under a cent and starts no compute.

### Permissions

To add: `tm-run` (the API) may write to the `uploads`/`pipeline` folders of the data bucket, call Gemini, create
pipeline runs on Vertex AI, and act as `tm-train`; `tm-train` may write the new run and model folders, start
custom training jobs on Vertex AI, and act as itself (the training component starts the job as `tm-train`).

The team's deploy account can't create service accounts or grant roles, and can't list accounts. The plan
therefore starts with a one-time grant script that Farzin runs as project owner (in Cloud Shell, as for the Cloud
Run roles); it can be rerun safely, creates `tm-train` if it is missing, and sets the bucket rule that deletes
app-started runs and work folders after 30 days (app-started runs get their own run-ID prefix so the rule can
tell them apart). Every cloud test waits on it.

Reported as already done (session -ad, 2026-11-10, from Farzin's Cloud Shell output; not checked from this
session): the Secret Manager API is on, the secret `wandb-api-key` exists, and `tm-train` exists and may read that
one secret. The secret has one enabled version, created 2026-11-08, so a key is in place. Still open: whether it
is Niloofar's key for her W&B project. The first training run shows it, since W&B refuses a key that can't write
there. If it has to be replaced, she adds the new version herself, so it passes through nobody else, and she
needs permission to add a version unless she is a project owner.

### Base branch (Claude's call)

This work builds on PR #31 (`farzingkh/ms3-run-threshold`), not `main`. Without #31, fusion writes no threshold
into `run.json` and the API opens every new run at 0.75 instead of the model's own threshold (19,045 values
auto-accepted instead of 2,819 on the calibrated run); #31 also edits `run_baseline.py`, which this work changes.
The PR targets #31's branch until #31 merges, so it also waits on Niloofar's review of #31.

## If time runs short (Claude's call)

Two days are left. The order of work follows what MS3 grades:

0. The owner script, then the smallest possible run on Agent Platform: one step on an existing image that reads
   and writes the bucket mount. It proves the permissions, the image pull and the mount before anything is built
   on them, while there is still time to get a missing permission granted.
1. The pipeline layout and the training pipeline with W&B (two MS3 deliverables).
2. The upload pipeline started from the terminal with a CSV as a fourth source, with the matching fallback and
   fusion reading every source.
3. The API endpoints, limits and the app's CSV run button and progress panel.
4. The paste mode (extract endpoint and confirmation table). This is dropped first.

## Left to the builder

The exact arguments of each component; how the API polls Vertex AI; the training job's machine type (CPU is
enough: the model is a logistic regression); the work-folder and run-ID naming; the names of the
new `run.json` and run-list fields; the Gemini prompt and model for extraction (`gemini-2.5-flash` is likely
enough); the progress UI's look; where the extraction's source sentences are kept; how the training step fetches
the secret (inside fusion's own code or entrypoint, within the constraints above); how the tuned run in the
training pipeline gets its rules; the mapping file's layout for a new source (ingestion's existing format); the
run-ID prefix for app-started runs; the machine size of each step; the local app's proxy setting; and the tests'
fixtures.

## Who needs to do what, once

| Who | What | Blocks |
|---|---|---|
| Farzin (project owner) | Run the owner script in Cloud Shell | every cloud test |
| Niloofar | Confirm the key in `wandb-api-key` is hers, or add hers | the training run's W&B log |
| Niloofar | Review PR #31, then the fusion changes here | merging |
| Andrew (or Farzin in his place) | Review the matching change here | merging |

## Done when

- From the app (run locally against the Cloud Run API), uploading a CSV and pasting an excerpt each produce a new
  run that opens for review; screenshots of both, and of the pipeline run in the Agent Platform console, go in
  `docs/evidence/`.
- The training pipeline has run in the cloud: screenshots of the pipeline run in the console, of its custom
  training job under Agent Platform > Training, of the W&B run it logged, and of the model folder in the bucket go
  in `docs/evidence/`.
- Both pipelines can be started from the terminal, and the README says how to build, deploy and run them, and
  what the owner and Niloofar each do once.
- One check that cloud and local agree: the upload pipeline's three steps run locally on the same input folder
  give the same fused values as the cloud run, or the differences are explained in the README.
- Tests, with CI green:
  - the pipelines compile, their steps run in the stated order with caching off, their images are named by
    commit, and the training component starts a custom container job on the fusion image with the W&B key absent
    from its arguments;
  - ingestion's new arguments, a source with a confirmed mapping (no Gemini call), and one without (Gemini mocked);
  - matching: a 3-row fourth source added to the fixture, the existing pairs' rows identical to a three-source
    run, the new pairs marked borrowed, a borrowed link that would give a company two records of one source is
    dropped, an empty or one-row source doesn't crash;
  - fusion reads a fourth source and writes the new `run.json` fields;
  - the API's extract, start and status endpoints (Gemini and Vertex AI mocked), input checks, and the limits
    counted from the mocked list of runs;
  - the app's mapping choice, public notice, run button, paste tab, progress panel and default-run rule.
- Evidence for the matching fallback (a script with saved output, not CI): Forbes records uploaded as the "new
  source" in a run that leaves Forbes out, plus made-up companies with common words (bank, energy), scored against
  the benchmark's gold matches as precision and recall.
