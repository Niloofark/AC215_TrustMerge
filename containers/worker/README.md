# TrustMerge worker

Takes queued jobs from Redis and runs the pipeline on them: ingestion, then matching, then fusion. A job adds an
uploaded source, or one company typed in by hand, to the benchmark. The API puts the job in the queue
([Jobs (MS4)](../api/README.md#jobs-ms4)) and the worker does the work.

The worker runs three kinds of RQ job: `prepare` (once per job), `match_chunk` (once per slice of the upload) and
`reduce` (once per job). The sections below say what each one does and what happens when something goes wrong.

## How a job runs

A job is a Redis hash (`tm:job:<job_id>`) and a folder (`data/jobs/<job_id>/`). The API (or `tm-worker submit-local`)
creates both and queues `prepare`. Then:

1. **`prepare`** copies the benchmark's CSVs and metadata, writes the upload with its IDs prefixed `<source>:` (unmapped
   columns dropped), and composes the schema mapping (the benchmark's saved rows plus the confirmed rows). It checks that
   every source has mapping rows, one of them for `id`. A source without them would send ingestion to Gemini, so the job
   fails with `mapping_incomplete` first. Then it runs ingestion once, splits the normalized upload into chunks of
   `TM_CHUNK_ROWS` rows, writes `chunks_total`, one `queued` entry per chunk and the stage `matching` in one step, and
   only then queues the chunks.
2. **`match_chunk`** runs matching on the benchmark plus its slice (`--labels-dir` is an empty folder: no gold labels in a
   user job). With Jev matching it then runs the Jev matcher on that chunk. When the last chunk succeeds, exactly one
   worker queues `reduce`.
3. **`reduce`** runs matching's `merge` stage (more than one chunk, or Jev matching), or copies chunk 000's outputs
   (one chunk, Splink). Then it runs fusion once (`--split none`, rules from `frozen/tuned_validation/`), checks the run,
   writes a durable publish marker, reserves the commit in Redis, and moves it into `TM_APP_RUNS_DIR` with one rename.
   The job is `succeeded` only after the rename. Afterwards it
   deletes `chunks/*/normalized/` and the upload pairs' saved Splink models (a failed job keeps both, so Retry can reuse
   them).

The Redis layout, folder layout and stage commands are in the MS4 plan; the job record, chunk entries and spec are JSON
Schemas in `docs/shared_formats/`. Every stage runs as an argument array in its own process group, with only `PATH`,
`LANG`, `HOME` and a few more in its environment. The Jev key (`OPENROUTER_API_KEY` and the `TM_JEV_*` names) reaches
only the Jev matcher and Jev fusion, never a command line. Each stage's output goes to
`data/jobs/<job_id>/logs/<step>.log` (first part and last part, at most 5 MB). Redis holds only fixed messages per error
code, never stderr, paths or secrets.

### Duplicates, crashes and restarts

| What happens | What the worker does |
|---|---|
| RQ delivers a step twice | The step takes a claim (`SET NX`, `tm:job:<id>:claim:<step>`) first. The second delivery finds it taken and returns. Two chunks that finish together queue `reduce` once (`claim:reduce-enqueue`). |
| A step fails | The first failure wins: `error_code`, the stage, a fixed message and `finished_at` are written in one Lua call. The step then re-raises, so RQ's failed registry shows it too. Chunks that start later mark themselves `skipped`. |
| An unexpected Python error | The job fails with the failure code of the stage it was in (`ingestion_failed`, `matching_failed`, `merge_failed`, `fusion_failed` or `publish_failed`). The traceback goes to the job's log, not to Redis. |
| A stage hangs | A stage gets the RQ timeout minus 60 s (all of a step's stages share it). The whole process group gets SIGTERM, then SIGKILL after 10 s. The job fails with `stage_timeout`. RQ's own timeout and a stop request kill the group too. |
| The job failed while a step still ran (for example `worker_lost` after a laptop slept) | The chunks finish, but nobody queues `reduce`. Before publish is reserved, the first terminal result wins. After reservation, ordinary failure is blocked until publish commits or aborts. |
| A worker dies | Every step holds a lease (`tm:job:<id>:lease:<step>`, 30 s, renewed every 10 s). Reconcile (at start, then every 30 s, in every worker) scans all jobs in batches. A step is alive if it holds a lease or its fixed-ID RQ job is queued, deferred or scheduled. RQ's `started` does not count: it stays set for about ten minutes after a kill. Reconcile finishes marked local submissions and publishes from either staging or the final run folder. Otherwise, a job with any dead step on two passes becomes `failed` with `worker_lost`, and the user can press Retry. |
| Redis restarts | The leases, reconcile and the fan-in catch Redis errors, log them and carry on. Redis runs with an append-only file (`appendfsync everysec`), so queued jobs and job records survive a kill and a restart. |
| A publish would overwrite a run | The job fails with `publish_conflict`. A published run is never overwritten. |

A Docker note: the worker is PID 1 of its container. A killed stage's orphaned grandchildren become zombies until the
container restarts. Adding `init: true` to the worker service in Compose would reap them.

## `tm-worker submit-local`

Starts a job without the API. It does what the API does for a batch job: writes `spec.json` and the upload, the job hash
and the `tm:jobs` entry, queues `prepare`, and prints the job ID.

```bash
docker compose exec worker tm-worker submit-local /data/sample_upload.csv /data/sample_upload_mapping.csv
docker compose exec redis redis-cli hgetall tm:job:<job_id>     # state, stage, chunks_total, run_id
```

The mapping CSV has the form of `schema_mapping.csv` (see `docs/evidence/ms3-pipelines/sample_upload_mapping.csv`) and
names exactly one source. `--matching-method` and `--fusion-method` pick the methods.

## The three stage environments

The worker does not import the other parts' code. It runs their command-line tools as subprocesses, each in its own
Python environment, built from that part's own `pyproject.toml` and `uv.lock`:

| Stage | Environment | Code | Command |
|---|---|---|---|
| ingestion | `/opt/venvs/ingestion` | `/opt/ingestion` | `python /opt/ingestion/cli.py` |
| matching | `/opt/venvs/matching` | `/opt/matching` | `python /opt/matching/cli.py` |
| fusion | `/opt/venvs/fusion` | `/opt/fusion` | `fusion-run` |

The worker's own code (`tm_worker`) is in the image's main environment, with only `rq` and `redis`. The stage tools
get a small environment (`PATH`, `LANG`, `HOME` and a few more), never the worker's credentials. The image also holds
`frozen/tuned_validation/`, the tuned fusion rules that a job gives fusion as `--from-run`
([its README](frozen/tuned_validation/README.md)).

## Run it

Start Docker with Compose, then from the repository root:

| How | Command |
|---|---|
| The whole app: API, review app, Redis and one worker | `scripts/app.sh up` |
| More workers | `scripts/app.sh workers 2` |
| Follow the logs | `scripts/app.sh logs` |
| Worker dev shell (tests, lint) | `containers/worker/docker-shell.sh` |

**Memory.** A matching run on the full benchmark peaks near 8 GiB, so each worker container may use up to
`TM_WORKER_MEM_LIMIT` (default `10g`) and `scripts/app.sh workers N` needs about N x 8 GiB, plus 2 GiB for Docker.
The small fixtures need far less (628 MiB at the peak, see `baseline_small/README.md`).

**Side by side.** Container names and host ports follow the environment, so a second copy of the app can run next to
the first:

```bash
COMPOSE_PROJECT_NAME=tm-two TM_API_PORT=9101 TM_WEB_PORT=3101 scripts/app.sh up
```

The image names (`trustmerge-api`, `trustmerge-worker`) are the same in every project, so a build in another
worktree retags them, and the next `scripts/app.sh up --no-build` of the first copy starts the other branch's image.
Running containers are not affected.

## Settings

All settings are `TM_*` environment variables, read at start. A bad value stops the worker with a message naming it.
The API reads the same names for the settings it shares ([API settings](../api/README.md#jobs-ms4)).

| Variable | Default | Meaning |
|---|---|---|
| `TM_REDIS_URL` | `redis://localhost:6379/0` | The job queue (Compose: `redis://redis:6379/0`) |
| `TM_JOBS_DIR` | `/data/jobs` | One sub-folder per job |
| `TM_APP_RUNS_DIR` | `/data/app_runs` | Where a finished job's run is published for the API |
| `TM_RUNS_DIR` | `/data/runs` | The benchmark's fusion runs |
| `TM_MODEL_STORE` | `/data/matching-models` | Matching's saved Splink models, reused between jobs |
| `TM_BENCH` | `/data/raw/madi` | The MaDI-Bench folder |
| `TM_BASELINE_DATA_DIR` | `<TM_BENCH>/use cases/companies/base/input/data` | The benchmark's source CSVs |
| `TM_BASELINE_MAPPING` | `/data/normalized/schema_mapping.csv` | The benchmark's saved schema mapping |
| `TM_FROZEN_TUNED_RUN` | `/opt/tm_worker/frozen/tuned_validation` | The run fusion takes its tuned rules from |
| `TM_CALIBRATED_MODEL_DIR` | The folder `/data/models/current.json` names if it holds a model, else `/data/models/20261111-051511_tuned_validation_pipeline__logreg` | The calibrated confidence model ([below](#the-calibrated-model)) |
| `TM_CHUNK_ROWS` | `2000` | Rows per matching chunk (200 to 20,000) |
| `TM_JEV_ENABLED` | `false` | Turns Jev on. Jev fusion needs a key too (`OPENROUTER_API_KEY`); Jev matching also needs the Jev matcher in the image |
| `OPENROUTER_API_KEY` | empty | Jev's key. Not a `TM_` name; Compose passes it from your environment or `.env`, empty if unset |
| `TM_JEV_MAX_USD_PER_RUN` | `1.0` | Most a Jev run may spend, in US dollars: 40% for matching (split evenly across the chunks), 60% for fusion |
| `TM_JEV_CACHE_DIR` | `/data/jev` | Where Jev fusion keeps its cache (`fusion-cache.jsonl`), shared by all jobs |
| `TM_TIMEOUT_PREPARE_S` | `1200` | Time limit of `prepare`, in seconds |
| `TM_TIMEOUT_CHUNK_S` | `2400` | Time limit of `match_chunk`, in seconds |
| `TM_TIMEOUT_REDUCE_S` | `2400` | Time limit of `reduce`, in seconds |
| `TM_INGESTION_CMD`, `TM_MATCHING_CMD`, `TM_FUSION_CMD`, `TM_JEV_MATCH_CMD` | the commands in the table above | The stage commands, as one line each |
| `TM_TEST_HOOKS` | off | `1` turns on the test hooks below. Only the system tests set it |
| `TM_TEST_SLOW_SOURCE`, `TM_TEST_DELAY_S`, `TM_TEST_FAIL_ONCE_SOURCE` | unset | With hooks on: a source with this name makes every chunk wait first, or fails fusion on the job's first run only |
| `TM_TEST_RECOVERY_TTL_S` | unset | With hooks on, step leases and publish recovery locks expire after this many seconds. Renewals and recovery scans run every third of that time. The minimum of 6 keeps the interval at 2 seconds or more. |

At start the worker writes what it can do (`jev`, `jev_matching`, `calibrated`, `chunk_rows`, its version) to the Redis
key `tm:capabilities`, and `GET /api/capabilities` passes it on. Two entries are about Jev:

- `jev` (shown as `fusion.jev`) is available when `TM_JEV_ENABLED` is true and a key is set.
- `jev_matching` (shown as `matching.jev`) needs the same, and also the Jev matcher command must answer `--help` with
  exit 0. A missing matcher turns off Jev matching only; Jev fusion stays on.

The key itself is never written.

### The calibrated model

The worker uses the model the training pipeline's gate last accepted, when it is on the data share:
`/data/models/current.json` names it (a copy of `gs://trustmerge-models/current.json`;
[Automatic retraining](../../README.md#automatic-retraining-ms5)), and the worker uses `/data/models/<that model>/` if
that folder has a `model.json`. **Nothing copies them to the share automatically**: after a promotion, copy both by
hand, the model folder first and `current.json` last:

```bash
model=$(gcloud storage cat gs://trustmerge-models/current.json | python3 -c 'import json, sys; print(json.load(sys.stdin)["model"])')
gcloud storage cp -r "gs://trustmerge-models/$model" data/models/
gcloud storage cp gs://trustmerge-models/current.json data/models/current.json
```

A `current.json` it cannot read, or one naming a folder that is not there, is ignored. Then it uses
`DEFAULT_CALIBRATED_MODEL` in `src/tm_worker/settings.py`, the model folder of the training pipeline run
`train-20261111-051511`: `gs://trustmerge-models/20261111-051511_tuned_validation_pipeline__logreg/`, the model in
use before the gate (`UPLOAD_MODEL` in `containers/ml-workflow/cli.py`). Neither is in Git or DVC. Copy it to
`data/models/20261111-051511_tuned_validation_pipeline__logreg` (Compose mounts `data/` at `/data`), or point
`TM_CALIBRATED_MODEL_DIR` at another copy, which overrides both. While no model folder is
found, the worker reports the calibrated method as not available.

## `tm-worker smoke`

Runs ingestion, matching on one chunk and fusion on the small files in `tests/fixtures`, the way one job would, and
checks that `fused.csv`, `candidates.csv` and `run.json` exist. It needs the stage tools, so it runs in the runtime
image:

```bash
scripts/check.sh worker-image   # builds the image, runs each stage tool with --help, then the smoke run
```

The last run took 26 s and peaked at 628 MiB. To run it by hand in the image:
`docker run --rm -v "$PWD/containers/worker/tests/fixtures":/fixtures:ro -v "$PWD/data/raw":/data/raw:ro trustmerge-worker tm-worker smoke --fixtures /fixtures`.
`--work-dir DIR` keeps the files, but DIR must be empty. CI runs `worker-image` in the system test job.

## Tests

Requires only Docker. From the repository root:

```bash
scripts/check.sh worker
```

This runs the checks in the worker's development container: `uv.lock` is current, Ruff lint and formatting, and
pytest with coverage (at least 70%). The dev image has a real `redis-server`, so the queue tests use a real Redis,
not a fake: its tests kill it with SIGKILL and restart it on the same append-only file. The stage tools are not in the
dev image; the tests use the fake stage tools in `tests/fake_stages/`, which record each call (arguments and the
environment's names) and write small files shaped like the real ones. `scripts/check.sh worker-image` covers the real
tools. `scripts/check.sh e2e` also starts the worker with the API.

| Test file | What it checks |
|---|---|
| `test_mapping.py` | Mapping composition, `mapping_incomplete` before ingestion runs, no Google variables in any stage |
| `test_chunks.py` | 4,500 rows give chunks of 2,000, 2,000 and 500; benchmark files byte-identical in every chunk; IDs prefixed |
| `test_tasks.py` | Stage order, fan-in, duplicates, failures, the guards, enqueue calls, cleanup, Jev arguments, test hooks |
| `test_timeouts.py` | A stage and its child die on a timeout, on SIGTERM being ignored and on RQ's own timeout |
| `test_publish.py` | Incomplete run, run ID mismatch, conflict, one rename, a job failed right before the rename |
| `test_reconcile.py` | Expired leases, live leases, queued RQ jobs, `started` jobs, lost reduce enqueue, queued jobs |
| `test_persistence.py` | Queue and job records survive `SIGKILL` and a graceful `SHUTDOWN` of Redis |
| `test_state.py`, `test_stages.py`, `test_local.py`, `test_skeleton.py`, `test_settings.py`, `test_shared_formats.py` | Redis writes, leases, command arrays, `submit-local`, capabilities, settings, JSON Schemas |

## The image: size and build time

Measured on 2026-11-30 on a 6-CPU Linux machine, with `docker compose build --no-cache worker`:

| | |
|---|---|
| Image size | 2.39 GB (`docker image ls trustmerge-worker`) |
| Cold build, no cache | 226 s |

It is big because it holds three Python environments: ingestion with PyDI, matching with Splink and DuckDB, and
fusion. `git` and `build-essential` are in the build stage only. With the cache, a rebuild reuses the three
environments unless a lock file of ingestion, matching or fusion changes. `scripts/app.sh up` builds this image, so
the first `up` of a clean clone is slower than before the worker existed. Docker keeps the build cache on disk, so
`docker builder prune` clears it when space is short.

## Files

| Path | What it is |
|---|---|
| `src/tm_worker/settings.py` | The settings above |
| `src/tm_worker/main.py` | The `tm-worker` command: capabilities, the reconcile thread, the RQ worker on the queues `tm-high` then `tm-default`, `smoke`, `submit-local` |
| `src/tm_worker/tasks.py` | The three jobs, the enqueue calls and the fan-in |
| `src/tm_worker/state.py` | Redis keys, the guarded writes (one Lua call each), claims, leases and chunk entries |
| `src/tm_worker/stages.py` | The stage commands, their environments and the process-group runner |
| `src/tm_worker/inputs.py` | Mapping composition, the coverage check, the prefixed upload and the chunk split |
| `src/tm_worker/publish.py` | The run checks, the rename and the cleanup after a publish |
| `src/tm_worker/reconcile.py` | Finds jobs whose worker died |
| `src/tm_worker/local.py` | `tm-worker submit-local` |
| `src/tm_worker/smoke.py` | `tm-worker smoke` |
| `frozen/tuned_validation/` | The tuned fusion rules every job uses |
| `tests/fixtures/` | `baseline_small/`, the small copy of the benchmark, and a sample upload ([README](tests/fixtures/baseline_small/README.md)) |
| `tests/fake_stages/` | One script that stands in for ingestion, matching, the Jev matcher and fusion in the tests |
| `Dockerfile` | Stages `base`, `stages` (the three environments), `dev` and `runtime` |

### Process one staged job

Run `tm-worker run-once /work/jobs/0123456789abcdef` in the worker runtime.
The folder must hold the accepted `spec.json` and `input/upload.csv`. Use a
private local folder on one filesystem. The worker uses the usual benchmark
and frozen tuned rules. It runs Splink and tuned fusion without a queue.
Only exit 0 prints the completed folder under `results/`. A failed attempt
leaves no published result. Exit 0 means a new result. Exit 3 means a previously
completed result passed the run checks. Exit 1 means the job failed. Stage logs
are private and live under `logs/<attempt>/`. Use fresh scratch space per cloud
execution and discard the whole folder at the end, including after a hard stop.

Exit 3 confirms a local result only. The caller must verify remote publication
before marking the job complete.

The caller must claim a Firestore lease and check job expiry before computing,
then recheck the lease and expiry before publishing a result to Cloud Storage.
This draft trains matching models inside the attempt. It runs chunks in sequence.
The cloud caller must bound the total execution time.

### Run an accepted job from Cloud Storage

`tm-worker run-cloud` takes a queued job from the named Firestore database.
Set `TM_CLOUD_PROJECT`, `TM_CLOUD_DATABASE`, `TM_CLOUD_BUCKET`, and an absolute
`TM_DEMO_ENDS_AT` time with a UTC offset. The dispatcher supplies `TM_CLOUD_JOB_ID`.
Set the Cloud Run task timeout to 600 seconds with zero automatic retries.

The worker claims a ten-minute lease, reads the staged input and runs Splink and
tuned fusion. It creates private result files and records their exact generations
and checksums in a manifest. Only the current lease holder can mark a job complete.
The worker copies the root job’s creation time to each object's retention metadata.

The worker starts its clock before it creates the Google clients. It allows 30 seconds
for process startup and shutdown, then reserves 120 seconds for publication and the
terminal status write. Every pipeline stage shares the remaining budget. Each upload
sets a per-request timeout from the time left on that clock. A hard kill can leave
an expired lease. When the owner opens the job again, the API marks it failed.
See the [Firestore and manifest contract](../../docs/shared_formats/cloud_jobs.md).

To run the opt-in SDK test, start a Firestore emulator and a local Storage emulator
that supports object generations and custom times. For example, start Firestore with
`gcloud emulators firestore start --host-port=127.0.0.1:8085` and fake-gcs-server
with `docker run --rm -p 127.0.0.1:4443:4443 fsouza/fake-gcs-server -scheme http -external-url http://127.0.0.1:4443`.
Then run this from `containers/worker`:

```sh
FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 STORAGE_EMULATOR_HOST=http://127.0.0.1:4443 \
  uv run pytest tests/integration/test_cloud_emulators.py
```
