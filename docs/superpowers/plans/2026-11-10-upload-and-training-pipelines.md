# Upload and Training Pipelines Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person adds a company source in the app (CSV or pasted excerpt) and gets a reviewable run from an Agent Platform pipeline, and the confidence model trains in the cloud as a Vertex AI custom training job logged in W&B.
**Architecture:** A new `containers/ml-workflow/` in the course layout (`dlops-io/ml-workflow`, `src/workflow`): `cli.py` holds the container components, the two KFP v2 pipelines and one flag per step; `model.py` holds the Python component that starts the custom training job on the fusion image. The pipelines run the existing ingestion, matching and fusion images by commit tag and pass files through a per-run work folder on the `/gcs/` mount. The API writes the work folder, submits the compiled upload pipeline from `gs://` without importing pipeline code, and counts its limits from Vertex AI's own run list; the app gets a mapping choice, a run button, a progress panel and a paste tab. `scripts/deploy.sh` builds, pushes, compiles, uploads and submits; a one-time owner script grants the permissions.
**Tech Stack:** Python 3.12, KFP `>=2.14.6`, `google-cloud-aiplatform>=1.120.0`, Splink 4.0.17 on DuckDB, PyDI, FastAPI, `google-genai` (Gemini on Vertex AI), React 18 + Vite + vitest, Docker, gcloud in `gcr.io/google.com/cloudsdktool/google-cloud-cli:592.0.0-slim`, Cloud Run, W&B.
**Spec:** docs/superpowers/specs/2026-11-10-upload-pipeline-design.md

## Global Constraints

- Branch `farzingkh/ms3-upload-pipeline`, built on PR #31 (`farzingkh/ms3-run-threshold`); the PR targets #31's branch until #31 merges.
- Project `trustmerge`, region `us-central1`. Buckets: `gs://trustmerge-data` (runs, pipeline work folders, `bench/`, `pipeline/templates/`, `pipeline_root`), `gs://trustmerge-models` (model folders).
- Service accounts: `tm-run@trustmerge.iam.gserviceaccount.com` runs the API; `tm-train@trustmerge.iam.gserviceaccount.com` runs both pipelines and the training job; the team deploy account `trustmerge-service-account` cannot grant roles.
- Images: `us-central1-docker.pkg.dev/trustmerge/trustmerge/<ingestion|matching|fusion|api>:<tag>`, built `--platform linux/amd64`; `<tag>` = 12-character commit, plus `-dirty` when any of `containers/{api,ingestion,matching,fusion,ml-workflow}` has uncommitted changes.
- Never build or run a `trustmerge-*:dev` or Compose tag (other sessions share them): local test runs use the host-tool forms the READMEs document (`uv run --locked pytest` in the container folder; `npm test` / `npm run build` in `containers/frontend`); the ml-workflow shell is built only as `trustmerge-ml-workflow:<tag>`; do not run `scripts/check.sh`, `scripts/openapi.sh` or `scripts/pipeline.sh` locally (CI runs `scripts/check.sh <part>`).
- Pipelines: `dsl.ContainerSpec(image=..., command=[], args=[...])`, one argument per list item, `.set_display_name()`, order by `.after()`, `set_caching_options(False)` on every task, and `aip.PipelineJob(..., pipeline_root="gs://trustmerge-data/pipeline_root", enable_caching=False)`.
- Time limit 60 minutes: each container step runs under `timeout 3600`, the training job gets `timeout=3600`, and the API cancels an upload run older than 60 minutes.
- Upload pipeline model folder (a setting in `cli.py`): `gs://trustmerge-models/20261026-2241_tuned_validation_pipeline__logreg/`. Superseded by PR #35, which set it to `20261110-190909_tuned_validation_pipeline__logreg` (retrained on the three-stage matcher).
- W&B: secret `wandb-api-key` (read as `projects/trustmerge/secrets/wandb-api-key/versions/latest`), `WANDB_ENTITY=niloofar_karimi-harvard-university`, `WANDB_PROJECT=trustmerge`; the key is never a pipeline parameter, job argument, environment value passed from the pipeline, log line, image layer or repo file.
- Key file `~/Harvard/CSCIE115/secrets/trustmerge-178282467af2.json` is passed only as `GOOGLE_APPLICATION_CREDENTIALS`, mounted read-only; never printed, copied or committed.
- API limits (settings): one pipeline run at a time, 10 runs a day (rolling 24 hours), uploads up to 25 MB and 20,000 rows, pastes up to 20,000 characters, extractions capped per hour in memory (30).
- Source names: letters, digits and single underscores, lowercased; not `schema_mapping`; no `__`; a name equal to `forbes`, `dbpedia` or `fullcontact` replaces that source (CSV only); record IDs become `<source>:<id>`.
- Upload runs, from the app and from the terminal alike: run and work-folder ID `upload-YYYYMMDD-HHMMSS-xxxx`; bucket rule deletes `runs/upload-` and `pipeline/upload-` after 30 days (so a terminal evidence run is deleted too; its screenshots stay); not in DVC. Training runs (`train-<stamp>`) are not deleted.
- Matching: `--min-training-pairs` default 100 (fixture tests pass 0), trained cutoff 0.01, `--borrowed-cutoff` 0.5, `--match-share` 1.
- Gemini: ingestion keeps `gemini-2.5-pro`; extraction uses `gemini-2.5-flash`.
- Public notice text, verbatim: `Runs are public. Don't add private data.`
- `$SCRATCH` means a folder outside the repo (`SCRATCH=$(mktemp -d)`).
- Every commit message ends with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- A CSV whose chosen ID column has repeated or blank values -> 422 naming the IDs/rows before anything is written (matching would otherwise stop minutes later). Pinned by `test_repeated_or_blank_ids_are_refused` in Task 12.
- Two columns mapped to one attribute, no column on the name, or a name column blank in every row -> 422 naming the problem, and the app keeps the run button disabled with the same message. Pinned by `test_mapping_problems_are_refused` (Task 12) and `mappingProblems` tests (Task 16).
- A source typed `Forbes ` (case, spaces) -> normalized to `forbes` and replaces the benchmark Forbes (its files and mapping rows left out); a paste named `forbes` -> 422. Pinned by `test_source_names_are_normalized_and_paste_cannot_replace` (Task 12) and `test_replacing_forbes_does_not_copy_the_benchmark_forbes` (Task 14).
- Vertex AI reports SUCCEEDED before the API's read-only bucket mount shows `runs/<id>/fused.csv` -> status stays `running` at step `fusion` until it does, so the app never opens a missing run. Pinned by `test_status_waits_until_the_run_folder_is_visible` in Task 13.
- Pasted key people listed as an array, or names and values with commas or quotes -> joined with `; ` (ingestion splits lists on `;` or `|`, not commas) and CSV-quoted, so `John Smith, Jr.` stays one name. Pinned by `test_key_people_are_joined_with_semicolons` and the `rowsToCsv` test in Task 18.

---

## Phase 0: permissions and the smallest Agent Platform run

### Task 1: Owner script (phase 0)

**Files:**
- Create: `scripts/owner-setup.sh`
- Modify: `README.md` (new section `## Run the pipelines on Agent Platform`, subsection `### Once: owner setup and the W&B key`)

**Interfaces:**
- Produces, idempotently: `tm-train` (created if `gcloud iam service-accounts describe` fails); project roles `roles/aiplatform.user` + `roles/logging.logWriter` for tm-train, `roles/aiplatform.user` for tm-run and the deployer; on `gs://trustmerge-data`: tm-train `roles/storage.objectAdmin` + `roles/storage.legacyBucketReader`, tm-run `roles/storage.legacyBucketReader` + `roles/storage.objectUser` with condition `resource.name.startsWith("projects/_/buckets/trustmerge-data/objects/pipeline/")` (title `api-writes-pipeline-folders`); on `gs://trustmerge-models`: tm-train `roles/storage.objectAdmin`, deployer `roles/storage.objectViewer`; `roles/artifactregistry.reader` on repository `trustmerge` for tm-train; `roles/iam.serviceAccountUser` on tm-train for tm-run, the deployer and tm-train itself; `roles/secretmanager.secretAccessor` on `wandb-api-key` for tm-train; optional `roles/secretmanager.secretVersionAdder` for `user:$NILOOFAR_EMAIL` when that variable is set; lifecycle rule `{"rule":[{"action":{"type":"Delete"},"condition":{"age":30,"matchesPrefix":["runs/upload-","pipeline/upload-"]}}]}` on `gs://trustmerge-data`.
- Decided here: tm-run writes only under `pipeline/` (the work folders); no `uploads/` folder is used.
- Consumed by: every cloud step from Task 2 on.

- [ ] **Step 1: Write the script.** `#!/bin/bash`, `set -euo pipefail`, header comment "Run once in Cloud Shell as a project owner; safe to rerun", variables `PROJECT=trustmerge REGION=us-central1` and the three account emails, then, in this order: `gcloud services enable aiplatform.googleapis.com secretmanager.googleapis.com --project "$PROJECT"`; create tm-train when missing; every binding listed above (`gcloud projects add-iam-policy-binding ... --condition=None`, `gcloud storage buckets add-iam-policy-binding`, `gcloud artifacts repositories add-iam-policy-binding`, `gcloud iam service-accounts add-iam-policy-binding`, `gcloud secrets add-iam-policy-binding`); the lifecycle rule last: print `gcloud storage buckets describe gs://trustmerge-data --format='json(lifecycle_config)'`, exit 1 with "The bucket has other lifecycle rules: merge them by hand" when that output has a `rule` and does not contain `upload-`, else `gcloud storage buckets update gs://trustmerge-data --lifecycle-file=<(printf '%s' '<rule JSON above>')`; end with `echo "owner setup done"`. Nothing secret is read or printed.
- [ ] **Step 2: Check the syntax.** Run `bash -n scripts/owner-setup.sh`. Expected: no output, exit 0.
- [ ] **Step 3: README.** Under the new section, a table "Who does what once" from the spec (Farzin runs `bash scripts/owner-setup.sh` in Cloud Shell; Niloofar confirms or adds the key with `printf %s "$WANDB_API_KEY" | gcloud secrets versions add wandb-api-key --project=trustmerge --data-file=-`), and what a good run prints.
- [ ] **Step 4: Commit.** `git add scripts/owner-setup.sh README.md && git commit -m "Owner script: tm-train, pipeline permissions and the 30-day rule for app runs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 5 (user: Farzin, in Cloud Shell as project owner).** Clone or upload the branch, run `bash scripts/owner-setup.sh`, then run it a second time. Expected both times: `Updated IAM policy` / `bindings:` blocks with no `ERROR`, the lifecycle JSON, and `owner setup done` as the last line; the second run creates nothing new. Paste the output into the session. An `ERROR` names the missing permission; fix the script line and rerun before Task 2's cloud step.

### Task 2: ml-workflow container and the smoke run (phase 0)

**Files:**
- Create: `containers/ml-workflow/{pyproject.toml,uv.lock,.python-version,Dockerfile,docker-shell.sh,docker-entrypoint.sh,.dockerignore,.gitignore,README.md,cli.py}`, `containers/ml-workflow/tests/test_cli.py`
- Modify: `scripts/check.sh` (`ALL_PARTS`, the `ingestion | matching | fusion | evaluation` case gains `ml-workflow`), `.github/workflows/tests.yml` (matrix `{ part: ml-workflow, name: 'ML workflow (pytest)', timeout: 15 }`), `.github/workflows/dev-shells.yml` (arm matrix part list), `scripts/deploy.sh` (helpers `image_tag`, `registry_login`, `ml_workflow`; command `pipeline-smoke`; usage), `README.md` (repository layout line)

**Interfaces:**
- `pyproject.toml`: `requires-python = ">=3.12,<3.13"`, dependencies `kfp>=2.14.6`, `google-cloud-aiplatform>=1.120.0`; dev group `pytest>=8.0`; `[tool.uv] package = false`; `[tool.pytest.ini_options] pythonpath = ["."]`, `testpaths = ["tests"]`. `.gitignore`: `compiled/`.
- `Dockerfile`: the course's (python:3.12-slim-bookworm, Google Cloud CLI from apt, `uv==0.13.6`, user `app` with `ARG APP_UID=1000`, `UV_PROJECT_ENVIRONMENT=/.venv`, `uv sync --frozen`, `ENTRYPOINT ["/bin/bash","docker-entrypoint.sh"]`).
- `docker-shell.sh`: exports `GCP_PROJECT=trustmerge`, `GCS_BUCKET_NAME=trustmerge-data`, `GCS_SERVICE_ACCOUNT=tm-train@trustmerge.iam.gserviceaccount.com`, `GCP_REGION=us-central1`, `IMAGE_TAG` (from the environment, else computed like `image_tag` in deploy.sh); image name `${TM_ML_WORKFLOW_IMAGE:-trustmerge-ml-workflow:dev}`; mounts the repo at `/repo`, workdir `/repo/containers/ml-workflow`; when `GOOGLE_APPLICATION_CREDENTIALS` is set, mounts that file (made absolute) read-only at `/secrets/gcp-key.json` and sets the variable to that path; `-it` only on a terminal; arguments run as a one-off command.
- `docker-entrypoint.sh`: activate `/.venv`; if the key file is readable, `gcloud auth activate-service-account --key-file "$GOOGLE_APPLICATION_CREDENTIALS" --quiet` and `gcloud config set project "$GCP_PROJECT" --quiet`; with arguments `exec "$@"`, else `exec /bin/bash` (unlike the course's, it runs arguments, because `scripts/check.sh` runs the tests through it).
- `cli.py` module values (env with defaults): `GCP_PROJECT`, `GCP_REGION`, `GCS_BUCKET_NAME`, `GCS_SERVICE_ACCOUNT`, `PIPELINE_ROOT = "gs://trustmerge-data/pipeline_root"`, `REGISTRY = "us-central1-docker.pkg.dev/trustmerge/trustmerge"`.
- `compile_pipeline(pipeline_func, name: str) -> Path` writes `compiled/<name>.yaml` (relative to the working folder).
- `submit(path: Path, display_name: str, job_id: str | None = None, parameter_values: dict | None = None, labels: dict | None = None) -> None`: `aip.init(project=GCP_PROJECT, location=GCP_REGION, staging_bucket=f"gs://{GCS_BUCKET_NAME}")`, then `aip.PipelineJob(display_name=..., template_path=str(path), pipeline_root=PIPELINE_ROOT, job_id=..., parameter_values=..., labels=..., enable_caching=False).run(service_account=GCS_SERVICE_ACCOUNT)`.
- `smoke_pipeline(image: str)`: one container component (display name `Mount check`) with `args=["bash", "-c", SMOKE]`, where `SMOKE` lists `/gcs/trustmerge-data/runs`, writes the UTC time to `/gcs/trustmerge-data/pipeline/smoke/$(hostname).txt` and prints it.
- Flags: `--smoke --image URI`; `--compile_only` (write the YAML, submit nothing) on every flag.
- `scripts/deploy.sh`: `image_tag` (rule in Global Constraints), `registry_login` (the existing access-token `docker login --password-stdin` with the `docker logout` trap, factored out of `api`), `ml_workflow <args>` = `TM_ML_WORKFLOW_IMAGE=trustmerge-ml-workflow:$(image_tag) IMAGE_TAG=$(image_tag) containers/ml-workflow/docker-shell.sh <args>`; `pipeline-smoke` = read the deployed API image with `gcloud run services describe "$SERVICE" --region "$REGION" --format='value(spec.template.spec.containers[0].image)'`, then `ml_workflow python cli.py --smoke --image "$image"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_cli.py`:
```python
API_IMAGE = "us-central1-docker.pkg.dev/trustmerge/trustmerge/api:abc123def456"

def test_smoke_pipeline_runs_one_step_on_the_given_image(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spec = yaml.safe_load(cli.compile_pipeline(cli.smoke_pipeline(API_IMAGE), "smoke").read_text())
    (executor,) = spec["deploymentSpec"]["executors"].values()
    container = executor["container"]
    assert container["image"] == API_IMAGE
    assert not container.get("command")            # command=[]: the image's entrypoint runs
    assert container["args"][:2] == ["bash", "-c"]
    assert "/gcs/trustmerge-data/pipeline/smoke/" in container["args"][2]

def test_submit_turns_caching_off_and_runs_as_tm_train(tmp_path, monkeypatch):
    calls = {}
    class FakeJob:
        def __init__(self, **kwargs): calls["job"] = kwargs
        def run(self, **kwargs): calls["run"] = kwargs
    monkeypatch.setattr(cli.aip, "init", lambda **kwargs: None)
    monkeypatch.setattr(cli.aip, "PipelineJob", FakeJob)
    cli.submit(tmp_path / "x.yaml", "trustmerge-smoke")
    assert calls["job"]["enable_caching"] is False
    assert calls["job"]["pipeline_root"] == "gs://trustmerge-data/pipeline_root"
    assert calls["run"] == {"service_account": "tm-train@trustmerge.iam.gserviceaccount.com"}
```
- [ ] **Step 2: Run and see them fail.** `cd containers/ml-workflow && uv lock && uv run --locked pytest -q`. Expected: `ModuleNotFoundError: No module named 'cli'` (or AttributeError once the file exists).
- [ ] **Step 3: Implement** the files and `cli.py` functions above; the `main()` argparse mirrors the course (`parser.add_argument("--smoke", action="store_true", ...)`).
- [ ] **Step 4: Run and see them pass.** Same command. Expected: `2 passed`. Also `bash -n scripts/deploy.sh scripts/check.sh containers/ml-workflow/docker-shell.sh`.
- [ ] **Step 5: README.** `containers/ml-workflow/README.md`: what the folder is (course layout, what differs on purpose: Artifact Registry by commit tag, images built by `scripts/deploy.sh`, no endpoint deploy), how to open the shell, the flags so far, tests.
- [ ] **Step 6: Commit.** `git add containers/ml-workflow scripts/check.sh scripts/deploy.sh .github/workflows/tests.yml .github/workflows/dev-shells.yml README.md && git commit -m "ml-workflow: course layout and a one-step smoke run on Agent Platform" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 7 (cloud, after Task 1 step 5).** `export GOOGLE_APPLICATION_CREDENTIALS=~/Harvard/CSCIE115/secrets/trustmerge-178282467af2.json && scripts/deploy.sh pipeline-smoke`. Expected: `View Pipeline Job:` console link, then (about 3-5 minutes) `PipelineJob run completed`; the task log in the console shows three run IDs from `runs/` and one UTC timestamp. A `403` names the missing permission: report it to Farzin and rerun the owner script after fixing it.

**Checkpoint (end of phase 0):** permissions, image pull and the `/gcs/` mount are proven; nothing user-facing yet.

## Phase 1: pipeline layout and the training pipeline with W&B

### Task 3: Ingestion folder arguments (phase 1)

Decided here: these arguments move from phase 2 to phase 1, because the training pipeline cannot run ingestion on the bucket while its paths are fixed (`containers/ingestion/cli.py:37-41`).

**Files:**
- Modify: `containers/ingestion/cli.py` (constants 37-41, `load_schema` 51-74, `load_sources` 80-89, `match_schemas` 95-127, `normalize_sources` 284-370, `write_sources` 383-393, `main` 396-416), `containers/ingestion/versioning.py` (`files_read` 93-108, `write_versioning` 135-170), `containers/ingestion/README.md` (Run it)
- Test: `containers/ingestion/test_cli.py`, `containers/ingestion/test_versioning.py` (its `write_versioning` call near line 39 passes `sources_dir`)

**Interfaces:**
- `python cli.py [--input-dir DIR] [--data-dir DIR] [--mapping FILE] [--output-dir DIR]`; defaults `/data/raw/madi/use cases/companies/base/input`, `<input-dir>/data`, `/data/normalized/schema_mapping.csv`, `/data/normalized`.
- `parse_args(argv: list[str] | None) -> argparse.Namespace`; `main(argv: list[str] | None = None)`.
- Step functions take keyword paths defaulting to the module constants read at call time (existing tests monkeypatch them): `load_schema(input_dir=None)`, `load_sources(data_dir=None)`, `match_schemas(sources, target_schema, df_target, mapping_path=None)`, `normalize_sources(sources, spec, input_dir=None)`, `write_sources(sources, output_dir=None)`.
- `versioning.files_read(input_dir, sources_dir, target_schema, source_names, mapping_path, mapping_cached)`; `write_versioning(*, data_dir, input_dir, sources_dir, output_dir, ...)`; `main` passes `data_dir=Path(os.path.commonpath([input_dir, sources_dir, output_dir, mapping]))`, which is `/data` for the defaults, so `data/normalized/manifest.json` keys stay byte-identical.

- [ ] **Step 1: Write the failing tests** in `test_cli.py`:
```python
def test_defaults_are_todays_paths():
    args = cli.parse_args([])
    assert (args.input_dir, args.data_dir, args.mapping, args.output_dir) == (
        cli.INPUT_DIR, cli.INPUT_DIR / "data", cli.MAPPING_PATH, cli.OUTPUT_DIR)

def test_main_reads_and_writes_the_given_folders(tmp_path):
    # tmp/madi/SOURCE.md and tmp/madi/use cases/companies/base/input/schemamatching copied from the repo;
    # tmp/work/input/data/example.csv (uri,company / example:1,Example Inc.); tmp/work/input/schema_mapping.csv
    # mapping example: uri -> id, company -> name
    cli.main(["--input-dir", str(bench_input), "--data-dir", str(work / "input/data"),
              "--mapping", str(work / "input/schema_mapping.csv"), "--output-dir", str(work / "normalized")])
    written = pd.read_csv(work / "normalized/example.csv")
    assert written.to_dict("records") == [{"record_id": "example:1", "source": "example", "name": "Example"}]
    manifest = json.loads((work / "normalized/manifest.json").read_text())
    assert all(key.startswith("data/") for key in manifest["inputs"])
```
- [ ] **Step 2: Run and see them fail.** `cd containers/ingestion && uv run --locked pytest -q test_cli.py -k "defaults_are or given_folders"`. Expected: `AttributeError: module 'cli' has no attribute 'parse_args'`.
- [ ] **Step 3: Implement** the signatures above; every use of `INPUT_DIR / "data"` becomes the data folder, taxonomy paths stay relative to `input_dir.parent`.
- [ ] **Step 4: Run all ingestion tests.** `cd containers/ingestion && uv run --locked pytest -q`. Expected: all pass, including `test_committed_manifest_matches_committed_files` and `test_committed_mapping_matches_base_but_rejects_hard` (these prove the default run is unchanged).
- [ ] **Step 5: README.** Arguments table under "Run it"; the defaults are the Compose paths.
- [ ] **Step 6: Commit.** `git add containers/ingestion && git commit -m "Ingestion: input, data, mapping and output paths as arguments" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 4: Fusion reads the W&B key from Secret Manager (phase 1)

Decided here: fusion's own `tracking.py` fetches the key with the standard library (metadata-server token, then the Secret Manager REST API), so Niloofar's image gains no dependency.

**Files:**
- Modify: `containers/fusion/src/fusion_engine/tracking.py` (docstring; `log_training_run` calls `ensure_api_key()` before `wandb.init`), `containers/fusion/README.md` ("Calibrated confidence (MS3)": W&B on Vertex AI)
- Test: `containers/fusion/tests/test_tracking.py` (create)

**Interfaces:**
- Env `WANDB_API_KEY_SECRET`: a Secret Manager version name, e.g. `projects/trustmerge/secrets/wandb-api-key/versions/latest`.
- `read_secret(name: str, urlopen=urllib.request.urlopen) -> str`: token from `http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token` (header `Metadata-Flavor: Google`), then `GET https://secretmanager.googleapis.com/v1/{name}:access` with `Authorization: Bearer <token>`, returns base64-decoded `payload.data`.
- `ensure_api_key(urlopen=urllib.request.urlopen) -> None`: nothing when `WANDB_API_KEY` is set or `WANDB_API_KEY_SECRET` is unset; otherwise sets `os.environ["WANDB_API_KEY"]`; on `HTTPError` raises `RuntimeError(f"could not read the W&B key from {name}: HTTP {code}")`.

- [ ] **Step 1: Write the failing tests:**
```python
SECRET = "projects/trustmerge/secrets/wandb-api-key/versions/latest"

def test_key_comes_from_secret_manager_and_is_never_logged(monkeypatch, caplog, capsys):
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    requests = []
    def fake_urlopen(request, timeout=None):
        requests.append(request)
        body = {"access_token": "tok"} if len(requests) == 1 else {"payload": {"data": base64.b64encode(b"s3cr3t-key").decode()}}
        return io.BytesIO(json.dumps(body).encode())
    tracking.ensure_api_key(urlopen=fake_urlopen)
    assert os.environ["WANDB_API_KEY"] == "s3cr3t-key"
    assert requests[1].full_url == f"https://secretmanager.googleapis.com/v1/{SECRET}:access"
    assert requests[1].get_header("Authorization") == "Bearer tok"
    out = capsys.readouterr()
    assert "s3cr3t-key" not in caplog.text + out.out + out.err

def test_an_existing_key_is_left_alone(monkeypatch):
    monkeypatch.setenv("WANDB_API_KEY", "from-env")
    monkeypatch.setenv("WANDB_API_KEY_SECRET", SECRET)
    tracking.ensure_api_key(urlopen=lambda *a, **k: pytest.fail("Secret Manager was called"))

def test_a_refused_secret_names_the_secret_not_the_key(monkeypatch):
    # first call returns a token, second raises HTTPError(url, 403, "Forbidden", {}, None)
    with pytest.raises(RuntimeError, match="wandb-api-key.*HTTP 403"):
        tracking.ensure_api_key(urlopen=refusing_urlopen)
```
- [ ] **Step 2: Run and see them fail.** `cd containers/fusion && uv run --locked pytest -q tests/test_tracking.py`. Expected: `AttributeError: module 'fusion_engine.tracking' has no attribute 'ensure_api_key'`.
- [ ] **Step 3: Implement** `read_secret` and `ensure_api_key`; call `ensure_api_key()` first in `log_training_run`.
- [ ] **Step 4: Run all fusion tests.** `cd containers/fusion && uv run --locked pytest -q`. Expected: all pass; `test_train_logs_to_wandb_offline` proves offline tracking is unchanged.
- [ ] **Step 5: README** paragraph: on Vertex AI the training job gets `WANDB_API_KEY_SECRET` and reads the latest version at run time; rotating the key needs no rebuild.
- [ ] **Step 6: Commit.** `git add containers/fusion && git commit -m "Fusion: read the W&B key from Secret Manager when the job runs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 5: Training pipeline and the custom training job (phase 1)

Decided here: the tuned run tunes its own rules (`fusion-run --method tuned --split validation`, no `--from-run`); the training job runs on `n1-standard-4` (CPU); ingestion steps get `set_cpu_limit("2").set_memory_limit("8G")`, matching and fusion steps `set_cpu_limit("4").set_memory_limit("16G")`; every container step gets `set_env_variable("GIT_SHA", tag)`. KFP v2 has no task timeout on Vertex AI, hence the `timeout 3600` argument prefix.

**Files:**
- Modify: `containers/ml-workflow/cli.py`, `containers/ml-workflow/README.md`
- Create: `containers/ml-workflow/model.py`, `containers/ml-workflow/tests/test_model.py`
- Test: `containers/ml-workflow/tests/test_cli.py`

**Interfaces:**
- Constants: `BENCH = "/gcs/trustmerge-data/bench/madi"`, `BENCH_INPUT = f"{BENCH}/use cases/companies/base/input"`, `BENCH_MAPPING = "/gcs/trustmerge-data/bench/schema_mapping.csv"`, `SCHEMA = f"{BENCH_INPUT}/schemamatching/target_schema.json"`, `WORK = "/gcs/trustmerge-data/pipeline"`, `MODELS = "/gcs/trustmerge-models"`, `TIME_LIMIT = "3600"`, `WANDB_SECRET`, `WANDB_ENTITY`, `WANDB_PROJECT` (Global Constraints values), `TRAIN_MACHINE = "n1-standard-4"`.
- `image(name: str, tag: str) -> str` = `f"{REGISTRY}/{name}:{tag}"`.
- `steps(tag: str) -> types.SimpleNamespace` of container components (args after `["timeout", TIME_LIMIT]`):
  - `ingestion(data_dir: str, mapping: str, output_dir: str)`: `python cli.py --input-dir BENCH_INPUT --data-dir {data_dir} --mapping {mapping} --output-dir {output_dir}`
  - `matching(normalized_dir: str, out_dir: str)`: `python cli.py --normalized-dir {normalized_dir} --schema SCHEMA --out-dir {out_dir}`
  - `fusion_tuned(normalized_dir: str, matching_dir: str, out_root: str, run_id: str)`: `fusion-run --method tuned --split validation --clusters pipeline --bench BENCH --normalized-dir ... --membership {matching_dir}/membership.csv --pairs {matching_dir}/pairs.csv --out-root {out_root} --run-id {run_id}`
  - `features(run_dir: str)`: `fusion-features --run {run_dir} --bench BENCH`
- `training_paths(stamp: str) -> dict[str, str]` (stamp `%Y%m%d-%H%M`, UTC): `job_id=f"train-{stamp}"`, `work=f"{WORK}/train-{stamp}"`, `normalized`, `matching`, `runs` (under work), `run_id=f"{stamp}_tuned_validation_pipeline"`, `run_dir`, `model_dir=f"{MODELS}/{run_id}__logreg"`.
- `training_pipeline(tag: str, stamp: str)`: `@dsl.pipeline(name="trustmerge-training-pipeline")`, no parameters; Ingestion (`data_dir=f"{BENCH_INPUT}/data"`, `mapping=BENCH_MAPPING`) -> Matching -> Fusion -> Features -> Training, display names exactly those.
- `model.py`: `@dsl.component(base_image="python:3.12-slim", packages_to_install=["google-cloud-aiplatform>=1.120.0"]) def model_training(project: str, location: str, staging_bucket: str, image: str, run_dir: str, model_dir: str, service_account: str, wandb_entity: str, wandb_project: str, wandb_secret: str, machine_type: str = "n1-standard-4", timeout_seconds: int = 3600)`; body: `aip.init(project=project, location=location, staging_bucket=staging_bucket)`; `aip.CustomContainerTrainingJob(display_name=f"trustmerge-fusion-train-{model_dir.rsplit('/', 1)[-1]}", container_uri=image, command=["fusion-train", "--run", run_dir, "--out", model_dir, "--wandb"])`; `.run(replica_count=1, machine_type=machine_type, service_account=service_account, environment_variables={"WANDB_ENTITY": wandb_entity, "WANDB_PROJECT": wandb_project, "WANDB_API_KEY_SECRET": wandb_secret}, timeout=timeout_seconds, sync=True)`. `WANDB_DIR` stays unset, so `tracking.py` uses a local temporary folder.
- Flags (all take `--tag` and `--compile_only`): `--training_pipeline`; one-step `--ingestion`, `--matching`, `--fusion`, `--features`, `--training`, each on `--work_id train-<stamp>` (`--ingestion` without it starts a new stamp). Submit display name `trustmerge-<flag>-<stamp>`, `job_id` = `training_paths(stamp)["job_id"]` for the whole pipeline.

- [ ] **Step 1: Write the failing tests** (`TAG = "abc123def456"`, `REG = "us-central1-docker.pkg.dev/trustmerge/trustmerge"`, helper `compiled(tmp_path, monkeypatch, func, name) -> dict`):
```python
def test_training_pipeline_runs_its_steps_in_order(tmp_path, monkeypatch):
    tasks = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, "20261111-1530"), "t")["root"]["dag"]["tasks"]
    key = {t["taskInfo"]["name"]: k for k, t in tasks.items()}
    assert set(key) == {"Ingestion", "Matching", "Fusion", "Features", "Training"}
    for before, after in [("Ingestion", "Matching"), ("Matching", "Fusion"), ("Fusion", "Features"), ("Features", "Training")]:
        assert tasks[key[after]]["dependentTasks"] == [key[before]]

def test_every_step_has_caching_off(...):
    assert not any(t.get("cachingOptions", {}).get("enableCache") for t in tasks.values())

def test_step_images_are_named_by_the_commit_tag(...):
    images = {e["container"]["image"] for e in spec["deploymentSpec"]["executors"].values()}
    assert images == {f"{REG}/ingestion:{TAG}", f"{REG}/matching:{TAG}", f"{REG}/fusion:{TAG}", "python:3.12-slim"}

def test_steps_keep_the_entrypoint_and_pass_each_argument_alone(...):
    # every container executor except the Python component: no command, args start ["timeout", "3600"],
    # and "--input-dir" is followed by "/gcs/trustmerge-data/bench/madi/use cases/companies/base/input" as one item

def test_nothing_in_the_pipeline_carries_the_wandb_key(...):
    text = (tmp_path / "compiled/t.yaml").read_text()
    assert re.findall(r"WANDB_API_KEY(?!_SECRET)", text) == []
    assert "wandb-api-key/versions/latest" in text   # the secret's name, not its value
```
and in `tests/test_model.py`:
```python
def test_training_starts_a_container_job_on_the_fusion_image_without_the_key(monkeypatch):
    recorded = {}
    fake = types.SimpleNamespace(init=lambda **k: recorded.setdefault("init", k),
                                 CustomContainerTrainingJob=FakeJob(recorded))   # records __init__ and run kwargs
    monkeypatch.setitem(sys.modules, "google.cloud.aiplatform", fake)
    monkeypatch.setattr(google.cloud, "aiplatform", fake, raising=False)
    model.model_training.python_func(project="trustmerge", location="us-central1",
        staging_bucket="gs://trustmerge-data/pipeline_root", image=f"{REG}/fusion:{TAG}",
        run_dir="/gcs/trustmerge-data/pipeline/train-20261111-1530/runs/20261111-1530_tuned_validation_pipeline",
        model_dir="/gcs/trustmerge-models/20261111-1530_tuned_validation_pipeline__logreg",
        service_account="tm-train@trustmerge.iam.gserviceaccount.com", wandb_entity="niloofar_karimi-harvard-university",
        wandb_project="trustmerge", wandb_secret="projects/trustmerge/secrets/wandb-api-key/versions/latest")
    job, run = recorded["job"], recorded["run"]
    assert job["container_uri"] == f"{REG}/fusion:{TAG}"
    assert job["command"][0] == "fusion-train" and "--wandb" in job["command"]
    assert run["service_account"] == "tm-train@trustmerge.iam.gserviceaccount.com"
    assert run["sync"] is True and run["timeout"] == 3600
    assert "WANDB_API_KEY" not in run["environment_variables"]
    assert not any("WANDB_API_KEY=" in a for a in job["command"] + list(run.get("args") or []))
```
- [ ] **Step 2: Run and see them fail.** `cd containers/ml-workflow && uv run --locked pytest -q`. Expected: `AttributeError: module 'cli' has no attribute 'training_pipeline'` and `ModuleNotFoundError: No module named 'model'`.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run and see them pass.** Same command. Expected: all pass.
- [ ] **Step 5: README:** the flags table (course names), the work folder layout, the time limit.
- [ ] **Step 6: Commit.** `git add containers/ml-workflow && git commit -m "ml-workflow: training pipeline with a Vertex AI custom training job on the fusion image" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 6: Deploy and run the training pipeline (phase 1)

**Files:**
- Modify: `scripts/deploy.sh` (commands `bench`, `pipelines`, `train`; usage), `README.md` (section from Task 1: build, deploy and run the training pipeline; Milestone 3 table row "A serverless training run on Vertex AI"; "Changes since Milestone 2"), `containers/ml-workflow/README.md`
- Create: `docs/evidence/ms3-pipelines/README.md`, screenshots (user)

**Interfaces:**
- `scripts/deploy.sh bench`: through `gcloud_run` (data mounted read-only), `gcloud storage cp /data/raw/madi/SOURCE.md gs://trustmerge-data/bench/madi/SOURCE.md`, `gcloud storage cp -r "/data/raw/madi/use cases/companies/base/input" "gs://trustmerge-data/bench/madi/use cases/companies/base/"`, `gcloud storage cp /data/normalized/schema_mapping.csv gs://trustmerge-data/bench/schema_mapping.csv`. Safe to rerun.
- `scripts/deploy.sh pipelines`: `registry_login`, then build and push `ingestion`, `matching` and `fusion` (`--target runtime`) as `$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/<name>:$(image_tag)`; prints the tag. (Task 11 adds the template upload.)
- `scripts/deploy.sh train`: `ml_workflow python cli.py --training_pipeline`.

- [ ] **Step 1: Implement** the three commands and their usage lines.
- [ ] **Step 2: Check.** `bash -n scripts/deploy.sh && scripts/deploy.sh -h`. Expected: the usage lists `bench`, `pipelines`, `train`, `pipeline-smoke`.
- [ ] **Step 3: Commit.** `git add scripts/deploy.sh && git commit -m "deploy.sh: benchmark upload, pipeline images and the training run" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 4 (cloud).** With the key exported: `scripts/deploy.sh bench` (expected: `Copying ... Completed files 3x/...`, no error), `scripts/deploy.sh pipelines` (expected: three `digest: sha256:...` lines and the tag), then `scripts/deploy.sh train`. Expected: console link; Ingestion, Matching, Fusion, Features succeed; the Training step's log shows the custom job's link; about 20-30 minutes in all; `PipelineJob run completed`. The custom job's log ends with fusion's training summary and `W&B run: https://...`.
- [ ] **Step 5 (user: Niloofar, only if the job log shows a W&B 401/403 or "invalid API key").** She runs `printf %s "$WANDB_API_KEY" | gcloud secrets versions add wandb-api-key --project=trustmerge --data-file=-` (needs the `secretVersionAdder` grant from Task 1 if she is not an owner). Expected: `Created version [2] of the secret [wandb-api-key].` Then rerun `scripts/deploy.sh train`.
- [ ] **Step 6 (user: Farzin, screenshots into `docs/evidence/ms3-pipelines/`):** `training-pipeline.png` (Agent Platform > Pipelines, the run graph), `training-job.png` (Agent Platform > Training > Custom jobs, the job), `training-wandb.png` (the W&B run), `training-model-folder.png` (`gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/` in the Cloud Storage browser).
- [ ] **Step 7: README and evidence.** Root README: how to build (`pipelines`), upload the benchmark once (`bench`) and run (`train`, or `containers/ml-workflow/docker-shell.sh` then `python cli.py --training_pipeline`); where the model folder lands; that the upload pipeline keeps its model until `UPLOAD_MODEL` is changed in `cli.py`; MS3 table row marked done with links; evidence README lists the screenshots.
- [ ] **Step 8: Commit.** `git add README.md containers/ml-workflow/README.md docs/evidence/ms3-pipelines && git commit -m "Training pipeline: README and evidence of the cloud run" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

**Checkpoint (end of phase 1):** shippable on its own: the MS3 automated pipeline (training pipeline on Agent Platform) and the serverless training run logged in W&B, with screenshots.

## Phase 2: the upload pipeline from the terminal

### Task 7: Ingestion maps with Gemini only the sources the mapping file does not cover (phase 2)

**Files:**
- Modify: `containers/ingestion/cli.py` (`match_schemas` 95-127; new module-level `gemini_matcher(target_schema)` holding today's inline `LLMBasedSchemaMatcher` setup; `main`), `containers/ingestion/README.md` (step 3 and the Gemini paragraph)
- Test: `containers/ingestion/test_cli.py` (replace `test_cache_rejected_when_new_source_has_no_mapping`, lines 80-84)

**Interfaces:**
- `match_schemas(sources, target_schema, df_target, mapping_path=None, output_dir=None) -> pd.DataFrame`: rows of the mapping file are kept for the sources present (an unknown source in the file stays an error); each source without rows goes to `gemini_matcher(target_schema).match(df, df_target)`; the combined mapping is validated; `mapping.attrs["gemini_sources"]` lists the sources Gemini mapped; the combined mapping is written to `<output_dir>/schema_mapping.csv` when Gemini mapped a source or the mapping file is another path (never rewritten when it is the same file and Gemini was not called, as today).
- `main` passes `mapping_cached = not mapping.attrs["gemini_sources"]` to `write_versioning`.

- [ ] **Step 1: Write the failing tests:**
```python
def test_a_confirmed_mapping_needs_no_gemini_call(cached_mapping, monkeypatch, tmp_path):
    sources, target, _, path = cached_mapping
    monkeypatch.setattr(cli, "gemini_matcher", lambda *_: pytest.fail("Gemini was called"))
    mapping = cli.match_schemas(sources, {}, target, output_dir=tmp_path / "out")
    assert mapping.attrs["gemini_sources"] == []
    assert (tmp_path / "out/schema_mapping.csv").read_text() == path.read_text()

def test_a_source_the_mapping_does_not_cover_goes_to_gemini(cached_mapping, monkeypatch, tmp_path):
    sources, target, _, _ = cached_mapping
    sources["new_source"] = sources["example"].copy()
    sources["new_source"].attrs["dataset_name"] = "new_source"
    asked = []
    class FakeMatcher:
        def match(self, df, df_target):
            asked.append(df.attrs["dataset_name"])
            return pd.DataFrame([("new_source", "uri", "target_schema", "id"), ("new_source", "company", "target_schema", "name")],
                                columns=["source_dataset", "source_column", "target_dataset", "target_column"])
    monkeypatch.setattr(cli, "gemini_matcher", lambda *_: FakeMatcher())
    mapping = cli.match_schemas(sources, {}, target, output_dir=tmp_path / "out")
    assert asked == ["new_source"]
    assert set(mapping["source_dataset"]) == {"example", "new_source"}
    assert mapping.attrs["gemini_sources"] == ["new_source"]
    assert len(pd.read_csv(tmp_path / "out/schema_mapping.csv")) == 4
```
- [ ] **Step 2: Run and see them fail.** `cd containers/ingestion && uv run --locked pytest -q test_cli.py -k "gemini"`. Expected: the first fails with `KeyError: 'gemini_sources'`, the second with `ValueError: ... new_source: no mapping`.
- [ ] **Step 3: Implement** the interface; delete `test_cache_rejected_when_new_source_has_no_mapping` (its rule is the one replaced).
- [ ] **Step 4: Run all ingestion tests.** `cd containers/ingestion && uv run --locked pytest -q`. Expected: all pass; the committed-manifest and committed-mapping tests prove the default run still makes no Gemini call and rewrites nothing.
- [ ] **Step 5: README:** "Gemini maps only a source the mapping file does not cover, and the mapping used is written to the output folder."
- [ ] **Step 6: Commit.** `git add containers/ingestion && git commit -m "Ingestion: Gemini maps only the sources the mapping file does not cover" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 8: Matching decides per pair whether it trained (phase 2)

Found in the code: the 12-company fixture (`containers/matching/tests/test_run.py:14-57`) leaves comparison levels untrained in all three pairs (dbpedia__forbes 6, dbpedia__fullcontact 13, forbes__fullcontact 2), so `--min-training-pairs 0` turns off both size checks (pair counts and untrained levels) and only a Splink error makes a pair untrained. The real data trains every level and sees 312/7,750 (dbpedia__forbes), 530/5,306 (dbpedia__fullcontact) and 538/1,451 (forbes__fullcontact) pairs in the two passes, above the default 100.

**Files:**
- Modify: `containers/matching/cli.py` (docstring; `DEFAULT_MIN_TRAINING_PAIRS = 100`; `train_and_score` 228-298; `main` 376-409), `containers/matching/README.md` (Steps, Outputs)
- Test: `containers/matching/tests/test_run.py` (`_match` at 79-81 passes `"--min-training-pairs", "0"`; new tests), `containers/matching/tests/test_inputs.py` (verdict tests)

**Interfaces:**
- `--min-training-pairs N` (default 100; 0 turns the size checks off).
- `train_and_score(a, b, left, right, kinds)` keeps its return `(pairs, linker, info)`; `info` gains `training_pairs: [n_pass1, n_pass2 or None]` (from `splink.blocking_analysis.count_comparisons_from_blocking_rule(..., link_type="link_only", source_dataset_column_name="source")["number_of_comparisons_to_be_scored_post_filter_conditions"]` on `block_on(block)` and `block_on(train_col, f"{block}_prefix")`), `untrained_levels: int`, `prior: float` (the model's `probability_two_random_records_match`).
- `untrained_levels(model: dict) -> int`: non-null levels missing `m_probability` or `u_probability` in `linker.misc.save_model_to_json()`.
- `training_verdict(training_pairs: list[int | None] | None, untrained: int | None, error: str | None, min_pairs: int) -> str | None`: `None` = trained, else the reason (`"Splink stopped: <error>"`, `"training pass 1 saw 3 pairs (fewer than 100)"`, `"2 comparison levels untrained"`).
- `main`: each pair in `try/except Exception` around `train_and_score`; a pair where either side has no record with a name is `mode: "skipped"` (no settings built, no pairs); `metrics.json` per pair gains `mode` (`trained`/`skipped`; Task 9 adds `borrowed`), `training_pairs`, `untrained_levels`, `prior`, `reason`; when no pair is trained: `ValueError("no pair of sources could be trained: <pair>: <reason>; ...")`. Untrained pairs contribute no links until Task 9.

- [ ] **Step 1: Write the failing tests:**
```python
@pytest.mark.parametrize(("pairs", "untrained", "error", "minimum", "verdict"), [
    ([312, 7750], 0, None, 100, None),
    ([150, None], 0, None, 100, None),                      # no shared category: one pass
    ([3, 40], 0, None, 100, "training pass 1 saw 3 pairs (fewer than 100)"),
    ([150, 150], 2, None, 100, "2 comparison levels untrained"),
    (None, None, "EMTrainingException: no record pairs", 100, "Splink stopped: EMTrainingException: no record pairs"),
    ([3, 40], 2, None, 0, None),                            # 0: the 12-company fixture trains as today
    (None, None, "boom", 0, "Splink stopped: boom"),
])
def test_training_verdict(pairs, untrained, error, minimum, verdict):
    assert cli.training_verdict(pairs, untrained, error, minimum) == verdict

def test_untrained_levels_are_levels_without_m_or_u():
    model = {"comparisons": [{"comparison_levels": [{"is_null_level": True}, {"m_probability": 0.9, "u_probability": 0.1},
                                                    {"u_probability": 0.2}, {"m_probability": 0.1}]}]}
    assert cli.untrained_levels(model) == 2

def test_metrics_record_how_each_pair_was_trained(run):          # test_run.py
    for pair, m in json.loads((run / "metrics.json").read_text()).items():
        assert m["mode"] == "trained", pair
        assert len(m["training_pairs"]) == 2 and 0 < m["prior"] < 1

def test_no_trainable_pair_stops_with_a_clear_message(normalized, schema, tmp_path, restore_logging):
    with pytest.raises(ValueError, match="no pair of sources could be trained"):
        cli.main(["--normalized-dir", str(normalized), "--schema", str(schema), "--out-dir", str(tmp_path / "o"),
                  "--min-training-pairs", "1000"])
```
- [ ] **Step 2: Run and see them fail.** `cd containers/matching && uv run --locked pytest -q`. Expected: `AttributeError: ... 'training_verdict'` and unrecognized argument `--min-training-pairs`.
- [ ] **Step 3: Implement** the interfaces.
- [ ] **Step 4: Run all matching tests.** Same command. Expected: all pass, including every existing `test_run.py` test (clusters, sides, compared columns, one-to-one, cutoff, rerun byte-identical).
- [ ] **Step 5: README:** the new flag and metrics fields.
- [ ] **Step 6: Commit.** `git add containers/matching && git commit -m "Matching: decide per pair whether it trained, and record why" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 9: Matching borrows a trained model for pairs that can't train (phase 2)

**Files:**
- Modify: `containers/matching/cli.py` (constants `DEFAULT_BORROWED_CUTOFF = 0.5`, `DEFAULT_MATCH_SHARE = 1.0`; `shared_columns` factored out of `build_pair_settings` 205-218; new functions below; `main`), `containers/matching/README.md` ("When a pair of sources can't be trained")
- Create: `containers/matching/tests/test_borrowed.py`, `containers/matching/evidence/fallback_evidence.py`, `docs/evidence/ms3-matching-fallback/{README.md,output.txt}`
- Test: `containers/matching/tests/test_links_and_outputs.py` (rule test)

**Interfaces:**
- Flags `--borrowed-cutoff 0.5`, `--match-share 1.0` (argparse refuses values outside (0, 1]).
- `shared_columns(left, right, kinds) -> list[str]`.
- `choose_donor(shared: list[str], trained: dict[str, list[str]]) -> str`: most of `shared` among the donor's compared columns, then the smallest pair name.
- `borrowed_prior(n_left: int, n_right: int, share: float) -> float` = `share / max(n_left, n_right)`.
- `score_with_model(a, b, left, right, kinds, model: dict) -> tuple[pd.DataFrame, Linker]`: the donor's m and u values are used as they are (no u re-estimation); deep copy of the donor's `save_model_to_json()` dict with `probability_two_random_records_match` set; keep `["unique_id", "source", *compared, *(f"{c}_words" for text columns)]`, adding missing columns as all `None`; `Linker([left[keep], right[keep]], model, db_api=DuckDBAPI(), input_table_aliases=[a, b])`; predict at `MIN_PAIR_PROBABILITY`; same `id1/id2/score` frame and sort as `train_and_score`.
- `add_borrowed_links(raw, trained_links, borrowed_links) -> tuple[pd.DataFrame, dict[str, int]]` (borrowed frame has a `pair` column).
- `main` order: train every pair (Task 8); then each untrained, non-skipped pair borrows: donor, prior, `score_with_model`, one-to-one at `--borrowed-cutoff`; links from trained pairs plus accepted borrowed links go to `build_clusters` (unchanged). Borrowed scores are written to `pairs.csv` and `models/<pair>.json`. Metrics per borrowed pair: `mode: "borrowed"`, `borrowed_from`, `training_pairs`, `prior`, `cutoff` (0.5), `links_after_one_to_one`, `borrowed_links_dropped`, `reason`.

The rule (`add_borrowed_links`), as the spec's "never two records of one source" needs it:
```python
source = {rid: s for s, df in raw.items() for rid in df["record_id"]}
graph = nx.Graph()
graph.add_nodes_from(source)
graph.add_edges_from(zip(trained_links["id1"], trained_links["id2"]))
components = list(nx.connected_components(graph))
company = {rid: i for i, ids in enumerate(components) for rid in ids}
sources = {i: {source[r] for r in ids} for i, ids in enumerate(components)}
parent: dict[int, int] = {}
def root(i):
    while parent.get(i, i) != i:
        i = parent[i]
    return i
accepted, dropped = [], Counter()
for link in borrowed_links.sort_values(["score", "id1", "id2"], ascending=[False, True, True]).itertuples(index=False):
    a, b = root(company[link.id1]), root(company[link.id2])
    if a != b and sources[a] & sources[b]:
        dropped[link.pair] += 1
        continue
    if a != b:
        parent[b] = a
        sources[a] |= sources[b]
    accepted.append(link)
return pd.DataFrame(accepted, columns=borrowed_links.columns), dict(dropped)
```

- [ ] **Step 1: Write the failing tests.** In `test_links_and_outputs.py`:
```python
def test_a_borrowed_link_never_gives_a_company_two_records_of_one_source():
    raw = _sources(dbpedia=["d1", "d2"], forbes=["f1", "f2"], upload=["u1"])
    trained = _pairs([("d1", "f1", 0.9), ("d2", "f2", 0.9)])
    borrowed = pd.DataFrame({"id1": ["d1", "f2"], "id2": ["u1", "u1"], "score": [0.8, 0.7],
                             "pair": ["dbpedia__upload", "forbes__upload"]})
    accepted, dropped = cli.add_borrowed_links(raw, trained, borrowed)
    assert accepted[["id1", "id2"]].values.tolist() == [["d1", "u1"]]
    assert dropped == {"forbes__upload": 1}
```
In `test_borrowed.py` (imports `COMPANIES`, `_write_sources` from `test_run`; the upload table is `record_id,source,name,country,city,industry` with `upload:1` Exelon Corporation / United States / Chicago / Electric Utilities, `upload:2` Siemens Group / Germany / Munich / Industrial Conglomerates, `upload:3` Blue Harbor Bank / United States / Boston / Banks; no name equals an existing cleaned name, so Splink stops on these pairs):
```python
def test_the_donor_compares_most_shared_columns_then_comes_first_by_name():
    trained = {"dbpedia__forbes": ["name", "country", "industry", "assets", "revenue"],
               "dbpedia__fullcontact": ["name", "founded", "country", "city", "industry", "keypeople"],
               "forbes__fullcontact": ["name", "country", "industry"]}
    assert cli.choose_donor(["name", "country", "city", "industry"], trained) == "dbpedia__fullcontact"
    assert cli.choose_donor(["name", "country"], trained) == "dbpedia__forbes"

def test_the_starting_chance_is_the_share_over_the_larger_table():
    assert cli.borrowed_prior(3, 2000, 1.0) == 1 / 2000
    assert cli.borrowed_prior(2000, 3, 0.5) == 0.5 / 2000

def test_existing_pairs_rows_are_identical_to_a_three_source_run(three_and_four):   # both run with --min-training-pairs 0
    out3, out4 = three_and_four
    p4 = pd.read_csv(out4 / "pairs.csv", dtype=str)
    old = p4[~p4["record_id_r"].str.startswith("upload:")]
    assert old.to_csv(index=False) == (out3 / "pairs.csv").read_text()

def test_the_new_pairs_are_marked_borrowed(three_and_four):
    m = json.loads((three_and_four[1] / "metrics.json").read_text())
    for pair, n_other in [("dbpedia__upload", 12), ("forbes__upload", 14), ("fullcontact__upload", 12)]:
        assert m[pair]["mode"] == "borrowed" and m[pair]["cutoff"] == 0.5
        assert m[pair]["borrowed_from"] in {"dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact"}
        assert m[pair]["prior"] == pytest.approx(1 / n_other)
    assert {m[p]["mode"] for p in ("dbpedia__forbes", "dbpedia__fullcontact", "forbes__fullcontact")} == {"trained"}

def test_no_company_gets_two_records_of_one_source_through_a_borrowed_link(three_and_four):
    membership = pd.read_csv(three_and_four[1] / "membership.csv", dtype=str)
    with_upload = membership.groupby("cluster_id").filter(lambda g: (g["source"] == "upload").any())
    assert not with_upload.groupby("cluster_id")["source"].apply(lambda s: s.duplicated().any()).any()

@pytest.mark.parametrize(("rows", "mode"), [([], "skipped"), ([UPLOAD[2]], "borrowed")])
def test_an_empty_or_one_row_source_does_not_crash(rows, mode, tmp_path, schema, restore_logging):
    # three fixture sources + upload.csv with `rows` (header only when empty), --min-training-pairs 0
    assert {m["mode"] for p, m in metrics.items() if "upload" in p} == {mode}
    assert set(membership["record_id"]) >= {r[0] for r in rows}
```
- [ ] **Step 2: Run and see them fail.** `cd containers/matching && uv run --locked pytest -q tests/test_borrowed.py tests/test_links_and_outputs.py`. Expected: `AttributeError: module 'cli' has no attribute 'add_borrowed_links'` / `'choose_donor'`.
- [ ] **Step 3: Implement** the interfaces and the rule.
- [ ] **Step 4: Run all matching tests.** `cd containers/matching && uv run --locked pytest -q`. Expected: all pass.
- [ ] **Step 5: Prove the real data is unchanged.** `git show 02ae02f:containers/matching/cli.py > "$SCRATCH/cli_base.py"`, then from `containers/matching`: `uv run --locked python "$SCRATCH/cli_base.py" --normalized-dir ../../data/normalized --schema "../../data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json" --out-dir "$SCRATCH/base"` and the same with `cli.py` into `"$SCRATCH/new"`; `cmp "$SCRATCH/base/pairs.csv" "$SCRATCH/new/pairs.csv" && cmp "$SCRATCH/base/membership.csv" "$SCRATCH/new/membership.csv"`. Expected: no output (identical); `metrics.json` shows `mode: "trained"` for all three pairs.
- [ ] **Step 6: Evidence script.** `evidence/fallback_evidence.py --n 20 --out-dir DIR`: a normalized folder with `dbpedia.csv` and `fullcontact.csv` from `data/normalized`, and `upload.csv` = the first `--n` Forbes records (by `record_id`) that have a positive gold match in `forbes_2_dbpedia_all.csv`, source `upload`, IDs kept so the gold applies, plus five made-up companies (Blue Harbor Bank, Pinecrest Energy Holdings, Northwind Motor Group, Contoso Pharmaceuticals, Sakura Steel Industries) with IDs `made_up:1`..`made_up:5`; runs `cli.main` with default settings; prints each upload pair's mode, donor, prior and cutoff, then precision and recall of the upload-dbpedia and upload-fullcontact links against the gold positives (`forbes_2_dbpedia_all.csv`, `forbes_2_fullcontact_all.csv`, read with `header=None, names=["forbes", "other", "label"]`), and which made-up companies linked. Run `cd containers/matching && uv run --locked python evidence/fallback_evidence.py --n 20 --out-dir "$SCRATCH/fallback" | tee ../../docs/evidence/ms3-matching-fallback/output.txt`. Expected: both upload pairs `borrowed`, a precision and recall line per pair, a made-up-company line, no traceback. Write the evidence README with the numbers and the spec's caveat (one sample, false links still possible).
- [ ] **Step 7: README:** the borrowing rules, flags, metrics fields, and the evidence link.
- [ ] **Step 8: Commit.** `git add containers/matching docs/evidence/ms3-matching-fallback && git commit -m "Matching: borrow a trained model for pairs too small to train, with a stricter cutoff" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 10: Fusion reads every source and records the added one (phase 2)

**Files:**
- Modify: `containers/fusion/src/fusion_engine/candidates.py` (`load_normalized` 30-49), `containers/fusion/src/fusion_engine/run_baseline.py` (`parse_args` 76-117, `run_info` 333-346, new `_matching_pairs`), `containers/fusion/README.md` (Inputs, Outputs)
- Test: `containers/fusion/tests/test_added_source.py` (create)

**Interfaces:**
- `load_normalized(normalized_dir)`: the `SOURCES` present, in that order, then every other `*.csv` except `schema_mapping.csv`, sorted by name (three-source output unchanged).
- `fusion-run ... --added-source NAME [--started-from app|terminal]` (`--started-from` without `--added-source` is an argparse error; default `terminal`).
- With `--added-source`, `run.json` gains `added_source`, `started_from`, `matching_pairs` (`{"<a>__<b>": {"mode", "borrowed_from", "cutoff", "prior", "training_pairs"}}` for the pairs whose name has NAME as one side, read by `_matching_pairs(membership_path: Path, source: str) -> dict` from `<membership folder>/metrics.json` when present), and `description` gets one more sentence: `Adds the source NAME (from the app|from the terminal); <pair>: borrowed from <donor>, ...`. Without it, `run.json` is as today.

- [ ] **Step 1: Write the failing tests:**
```python
def test_load_normalized_reads_a_fourth_source_after_the_benchmark_ones(tmp_path):
    folder = copy of tests/fixtures/normalized + acme.csv (record_id acme:1, source acme, name Volkswagen AG, country Germany)
    (folder / "schema_mapping.csv").write_text("source_dataset,source_column,target_dataset,target_column\n")
    df = load_normalized(folder)
    assert list(dict.fromkeys(df["source"])) == ["forbes", "dbpedia", "fullcontact", "acme"]
    old = df[df["source"] != "acme"].reset_index(drop=True)
    pd.testing.assert_frame_equal(old, load_normalized(FIXTURES / "normalized")[old.columns])

def test_a_run_with_an_added_source_records_it_in_run_json(tmp_path):
    # membership = fixture membership + "acme:1,acme,c_vw"; metrics.json beside it with
    # {"acme__dbpedia": {"mode": "borrowed", "borrowed_from": "dbpedia__forbes", "cutoff": 0.5, "prior": 0.5,
    #   "training_pairs": None, ...}, "dbpedia__forbes": {"mode": "trained", ...}}
    out = run_baseline.main(["--method", "tuned", "--split", "none", "--clusters", "pipeline",
        "--from-run", str(FIXTURES / "validation_run"), "--normalized-dir", str(folder),
        "--membership", str(matching / "membership.csv"), "--pairs", str(FIXTURES / "pairs.csv"),
        "--out-root", str(tmp_path / "runs"), "--run-id", "upload-20261111-153012-ab12",
        "--added-source", "acme", "--started-from", "app", "--n-boot", "20"])
    info = json.loads((out / "run.json").read_text())
    assert (info["added_source"], info["started_from"]) == ("acme", "app")
    assert list(info["matching_pairs"]) == ["acme__dbpedia"]
    assert "borrowed from dbpedia__forbes" in info["description"]
    assert "acme" in set(pd.read_csv(out / "candidates.csv")["source"])

def test_started_from_needs_an_added_source():
    with pytest.raises(SystemExit):
        run_baseline.parse_args(["--split", "none", "--clusters", "pipeline", "--from-run", "x", "--started-from", "app"])
```
- [ ] **Step 2: Run and see them fail.** `cd containers/fusion && uv run --locked pytest -q tests/test_added_source.py`. Expected: the source list stops at `fullcontact`; `unrecognized arguments: --added-source`.
- [ ] **Step 3: Implement** the interfaces.
- [ ] **Step 4: Run all fusion tests.** `cd containers/fusion && uv run --locked pytest -q`. Expected: all pass; `tests/test_baseline.py` (candidates from the three-source fixture), `tests/test_calibrated.py` and `tests/test_run_cli.py` prove three-source runs are unchanged.
- [ ] **Step 5: README:** inputs ("every CSV in the normalized folder is a source") and the new `run.json` fields.
- [ ] **Step 6: Commit.** `git add containers/fusion && git commit -m "Fusion: read every normalized source and record an added source in run.json" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 11: Upload pipeline from the terminal, and the cloud-local check (phase 2)

**Files:**
- Modify: `containers/ml-workflow/cli.py`, `containers/ml-workflow/README.md`, `scripts/deploy.sh` (`pipelines` also compiles and uploads the template; commands `upload`, `local-check`; `gcloud_run` mounts `$GCLOUD_OUT_DIR` read-write at `/out` when set), `README.md` (upload pipeline from the terminal; Milestone 3 row "An automated ML pipeline"; "Cloud and local runs")
- Create: `docs/evidence/ms3-pipelines/{sample_upload.csv,sample_upload_mapping.csv,local-check.txt}`
- Test: `containers/ml-workflow/tests/test_cli.py`

**Interfaces:**
- `UPLOAD_MODEL = "20261026-2241_tuned_validation_pipeline__logreg"` (superseded by PR #35), `RUNS = "/gcs/trustmerge-data/runs"`.
- `steps(tag).fusion_calibrated(normalized_dir, matching_dir, run_id, source_name, started_from)`: `fusion-run --method calibrated --model /gcs/trustmerge-models/20261026-2241_tuned_validation_pipeline__logreg --split validation --clusters pipeline --bench BENCH --normalized-dir ... --membership ... --pairs ... --out-root /gcs/trustmerge-data/runs --run-id {run_id} --added-source {source_name} --started-from {started_from}`.
- `upload_pipeline(tag: str)`: `@dsl.pipeline(name="trustmerge-upload-pipeline")` with parameters `run_id: str`, `source_name: str`, `started_from: str = "terminal"`; `work = f"{WORK}/{run_id}"`; Ingestion (`{work}/input/data`, `{work}/input/schema_mapping.csv`, `{work}/normalized`) -> Matching (`{work}/normalized`, `{work}/matching`) -> Fusion.
- `new_run_id(now: datetime, suffix: str) -> str` = `f"upload-{now:%Y%m%d-%H%M%S}-{suffix}"` (suffix: 4 lowercase hex); the API uses the same format (Task 13).
- `compose_mapping(bench_csv: str, source: str, extra_csv: str | None) -> str`: bench rows whose `source_dataset` is `source` dropped, `extra_csv` rows appended.
- `prepare_work_folder(client, run_id: str, csv_path: Path, source: str, mapping_path: Path | None) -> None`: uploads `pipeline/<run_id>/input/data/<source>.csv` and `pipeline/<run_id>/input/schema_mapping.csv` (= `compose_mapping(<bench/schema_mapping.csv>, source, <mapping_path text or None>)`); copies `bench/madi/use cases/companies/base/input/data/<s>.csv` and `<s>_metadata.json` for `s` in forbes, dbpedia, fullcontact except `source`.
- `--upload_pipeline --csv FILE --source NAME [--mapping FILE] [--compile_only]` (`--csv` and `--source` required unless `--compile_only`): compile-only writes `compiled/upload_pipeline.yaml`; otherwise prepares the folder and calls `submit(..., display_name=f"trustmerge-upload-pipeline-{run_id}", job_id=run_id, parameter_values={"run_id": run_id, "source_name": source, "started_from": "terminal"}, labels={"tm_pipeline": "upload", "tm_source": source, "tm_started_from": "terminal"})`. Without `--mapping` the new source has no rows, so ingestion asks Gemini.
- `--local_commands --template FILE --run_id ID --source_name NAME --started_from VALUE`: prints, in DAG order, one shell-quoted `docker run --rm --platform linux/amd64 -v "$LOCAL_GCS/trustmerge-data:/gcs/trustmerge-data" -v "$LOCAL_GCS/trustmerge-models:/gcs/trustmerge-models:ro" <image> <args>` line per container step, with the template's parameter placeholders substituted.
- Template in the bucket: `gs://trustmerge-data/pipeline/templates/<tag>.yaml` (the upload pipeline; the training pipeline is compiled at each submit); `scripts/deploy.sh pipelines` ends with `ml_workflow bash -c "python cli.py --upload_pipeline --compile_only && gcloud storage cp compiled/upload_pipeline.yaml gs://trustmerge-data/pipeline/templates/<tag>.yaml"`.
- `scripts/deploy.sh upload <csv> <source> [<mapping.csv>]` (paths relative to the repo root, passed as `/repo/<path>`); `scripts/deploy.sh local-check <run_id> <source>`: downloads (with `GCLOUD_OUT_DIR`) the run's `pipeline/<id>/input/`, `bench/`, the model folder and the cloud `runs/<id>/fused.csv` and `run.json` into `$SCRATCH`-style temp folders, prints each upload pair's `mode` from the cloud `pipeline/<id>/matching/metrics.json`, logs in to the registry, runs the `--local_commands` output with `LOCAL_GCS` set, and compares the two `fused.csv` files sorted: prints `fused.csv: identical (<n> rows)` or the diff.

- [ ] **Step 1: Write the failing tests:**
```python
def test_upload_pipeline_runs_ingestion_matching_fusion_in_order(tmp_path, monkeypatch): ...  # as in Task 5, three steps
def test_upload_pipeline_takes_only_the_run_id_source_and_origin(...):
    assert set(spec["root"]["inputDefinitions"]["parameters"]) == {"run_id", "source_name", "started_from"}
def test_upload_fusion_uses_the_settings_model_and_writes_to_the_runs_folder(...):
    args = fusion_executor["container"]["args"]
    assert args[args.index("--model") + 1] == "/gcs/trustmerge-models/20261026-2241_tuned_validation_pipeline__logreg"
    assert args[args.index("--out-root") + 1] == "/gcs/trustmerge-data/runs"
    assert args[args.index("--method") + 1] == "calibrated"
    # plus caching off and images by tag, as in Task 5
def test_new_run_ids_fit_vertex_job_ids_and_run_folders():
    run_id = cli.new_run_id(datetime(2026, 11, 11, 15, 30, 12), "ab12")
    assert run_id == "upload-20261111-153012-ab12"
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,127}", run_id)
def test_compose_mapping_replaces_an_existing_source():
    bench = (REPO / "data/normalized/schema_mapping.csv").read_text()
    out = pd.read_csv(io.StringIO(cli.compose_mapping(bench, "forbes", "source_dataset,source_column,target_dataset,target_column\nforbes,Company,target_schema,name\n")))
    assert out[out.source_dataset == "forbes"]["source_column"].tolist() == ["Company"]
    assert (out.source_dataset == "dbpedia").sum() == 9
def test_prepare_work_folder_leaves_out_the_replaced_benchmark_source(tmp_path):  # fake storage client records uploads and copies
    assert copied == {f"pipeline/{RID}/input/data/{n}" for n in ["dbpedia.csv", "dbpedia_metadata.json", "fullcontact.csv", "fullcontact_metadata.json"]}
def test_local_commands_repeat_the_cloud_arguments(tmp_path, monkeypatch):
    # compile the upload pipeline, then --local_commands with run_id/source: three lines, each with the step image
    # and the same args as the executor, placeholders replaced by "upload-20261111-153012-ab12" and "acme"
```
- [ ] **Step 2: Run and see them fail.** `cd containers/ml-workflow && uv run --locked pytest -q`. Expected: `AttributeError: module 'cli' has no attribute 'upload_pipeline'`.
- [ ] **Step 3: Implement** the interfaces and the deploy.sh changes; write `sample_upload.csv` (about 10 companies: real ones written differently from the benchmark, e.g. Exelon Corporation, Siemens AG, Toyota Motor Corporation, Deutsche Börse AG, plus made-up ones with common words, e.g. Blue Harbor Bank, Pinecrest Energy Holdings; columns `ref,company_name,hq_city,country,sector,founded_year,revenue_usd,ceo`, `ref` values like `S01`) and `sample_upload_mapping.csv` in ingestion's format (`source_dataset,source_column,target_dataset,target_column,score,notes`, source `sample_upload`, `ref` -> `id`, IDs written as `sample_upload:S01` in the CSV so they cannot collide).
- [ ] **Step 4: Run and see them pass.** Same command, and `bash -n scripts/deploy.sh`. Expected: all pass.
- [ ] **Step 5: Commit.** `git add containers/ml-workflow scripts/deploy.sh docs/evidence/ms3-pipelines/sample_upload.csv docs/evidence/ms3-pipelines/sample_upload_mapping.csv && git commit -m "ml-workflow: upload pipeline, terminal runs and the local re-run of a cloud run" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 6 (cloud).** `scripts/deploy.sh pipelines` (expected: three pushes and `Copying file://compiled/upload_pipeline.yaml to gs://trustmerge-data/pipeline/templates/<tag>.yaml`), then `scripts/deploy.sh upload docs/evidence/ms3-pipelines/sample_upload.csv sample_upload docs/evidence/ms3-pipelines/sample_upload_mapping.csv`. Expected: the run ID `upload-...`, console link, three steps succeed in about 10-15 minutes, `PipelineJob run completed`; `curl -s "$(scripts/deploy.sh url)/api/runs"` lists the run ID; `curl -s "$(scripts/deploy.sh url)/api/runs/<id>"` shows source `sample_upload` with its record count.
- [ ] **Step 7 (cloud, no mapping).** `scripts/deploy.sh upload docs/evidence/ms3-pipelines/sample_upload.csv sample_nomap`. Expected: succeeds; the Ingestion log says Gemini mapped `sample_nomap` only.
- [ ] **Step 8 (cloud vs local).** `scripts/deploy.sh local-check <id from step 6> sample_upload | tee docs/evidence/ms3-pipelines/local-check.txt`. Expected: the upload pairs listed as `borrowed` (or `trained` for a pair with enough exact names) and `fused.csv: identical (<n> rows)`. Any difference is explained in the root README paragraph "Cloud and local runs".
- [ ] **Step 9 (user: Farzin):** screenshot `upload-pipeline-terminal.png` of the run graph in Agent Platform > Pipelines into `docs/evidence/ms3-pipelines/`.
- [ ] **Step 10: README:** how to run the upload pipeline from the terminal (both ways), what lands where, the run ID prefix and 30-day rule, the cloud-local check; MS3 row marked done. Commit: `git add README.md containers/ml-workflow/README.md docs/evidence/ms3-pipelines && git commit -m "Upload pipeline: README and evidence of a terminal run" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

**Checkpoint (end of phase 2):** shippable on its own: a new source added from the terminal runs ingestion, matching with the fallback and calibrated fusion in the cloud, and the run opens in the deployed app.

## Phase 3: API endpoints, limits and the app's CSV run

### Task 12: API upload checks and work-folder files (phase 3)

**Files:**
- Create: `containers/api/src/trustmerge_api/uploads.py`, `containers/api/tests/test_uploads.py`

**Interfaces:**
- `BENCHMARK_SOURCES = ("forbes", "dbpedia", "fullcontact")`, `RECORD_ID_COLUMN = "tm_record_id"`, `class UploadError(ValueError)`.
- `source_name(raw: str, kind: Literal["csv", "paste"]) -> str`: strip and lowercase; must match `^[a-z0-9]+(?:_[a-z0-9]+)*$`, be at most 40 characters and not `schema_mapping`; for `paste`, not a benchmark name.
- `source_table(df: pd.DataFrame, mapping: dict[str, str], source: str, attributes: Iterable[str], max_rows: int) -> tuple[bytes, list[tuple[str, str]]]`: `df` read as the preview reads it (`dtype=str, keep_default_na=False`); `mapping` values are an attribute, `"id"` or `""`; returns the CSV (`tm_record_id` first, then the mapped columns in file order) and the mapping rows `[("tm_record_id", "id"), (column, attribute), ...]`. IDs: `f"{source}:{value}"` from the `"id"` column, else `f"{source}:{row}"` from 1.
- `compose_mapping(bench_csv: str, source: str, rows: list[tuple[str, str]]) -> bytes`: bench rows of `source` dropped; rows `(source, column, "target_schema", attribute, 1.0, "confirmed_in_app")` appended; ingestion's header.

- [ ] **Step 1: Write the failing tests:**
```python
def test_source_names_are_normalized_and_paste_cannot_replace():
    assert uploads.source_name(" Forbes ", "csv") == "forbes"
    with pytest.raises(UploadError, match="another name"):
        uploads.source_name("forbes", "paste")
    for bad in ("a__b", "_acme", "acme_", "schema_mapping", "acme-co", "", "a" * 41):
        with pytest.raises(UploadError):
            uploads.source_name(bad, "csv")

def test_mapping_problems_are_refused():
    df = pd.DataFrame({"Company": ["Acme", "Globex"], "Sales": ["1", "2"], "Revenue": ["1", "2"], "Blank": ["", " "]})
    cases = [({"Sales": "revenue", "Revenue": "revenue", "Company": "name"}, "two columns are mapped to revenue"),
             ({"Sales": "revenue"}, "no column is mapped to the company name"),
             ({"Blank": "name"}, "no row has a company name"),
             ({"Company": "name", "Sales": "profit"}, "unknown attribute 'profit'"),
             ({"Company": "name", "Nope": "city"}, "no column 'Nope'")]
    for mapping, message in cases:
        with pytest.raises(UploadError, match=message):
            uploads.source_table(df, mapping, "acme", ATTRIBUTES, 20_000)

def test_repeated_or_blank_ids_are_refused():
    with pytest.raises(UploadError, match="record IDs repeat: 'A'"):
        uploads.source_table(pd.DataFrame({"n": ["x", "y", "z"], "i": ["A", "A", "B"]}), {"n": "name", "i": "id"}, "acme", ATTRIBUTES, 20_000)
    with pytest.raises(UploadError, match="record IDs are blank in rows 2, 3"):
        uploads.source_table(pd.DataFrame({"n": ["x", "y", "z"], "i": ["A", "", " "]}), {"n": "name", "i": "id"}, "acme", ATTRIBUTES, 20_000)

def test_rows_get_prefixed_ids_and_only_mapped_columns():
    table, rows = uploads.source_table(pd.DataFrame({"Company": ["Acme"], "Note": ["x"], "Rev": ["5"]}),
                                       {"Company": "name", "Note": "", "Rev": "revenue"}, "acme", ATTRIBUTES, 20_000)
    assert table.decode().splitlines() == ["tm_record_id,Company,Rev", "acme:1,Acme,5"]
    assert rows == [("tm_record_id", "id"), ("Company", "name"), ("Rev", "revenue")]

def test_row_limits():
    with pytest.raises(UploadError, match="no rows"): uploads.source_table(pd.DataFrame({"c": []}), {"c": "name"}, "acme", ATTRIBUTES, 2)
    with pytest.raises(UploadError, match="at most 2 rows"): uploads.source_table(pd.DataFrame({"c": ["a", "b", "c"]}), {"c": "name"}, "acme", ATTRIBUTES, 2)

def test_compose_mapping_replaces_the_benchmark_rows_of_the_same_source():
    bench = (REPO / "data/normalized/schema_mapping.csv").read_text()
    out = pd.read_csv(io.BytesIO(uploads.compose_mapping(bench, "forbes", [("tm_record_id", "id"), ("Company", "name")])))
    assert out[out.source_dataset == "forbes"]["notes"].unique().tolist() == ["confirmed_in_app"]
    assert (out.source_dataset == "dbpedia").sum() == 9
```
- [ ] **Step 2: Run and see them fail.** `cd containers/api && uv run --locked pytest -q tests/test_uploads.py`. Expected: `ModuleNotFoundError: No module named 'trustmerge_api.uploads'`.
- [ ] **Step 3: Implement** `uploads.py`.
- [ ] **Step 4: Run the API checks.** `cd containers/api && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked pytest -q`. Expected: clean, all pass.
- [ ] **Step 5: Commit.** `git add containers/api/src/trustmerge_api/uploads.py containers/api/tests/test_uploads.py && git commit -m "API: check an uploaded source and build its work-folder files" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 13: API pipeline-run endpoints and limits (phase 3)

Decided here: the API polls on demand (each `GET` reads the job from Vertex AI; no background thread); the daily count is a rolling 24 hours of this pipeline's runs (app and terminal), listed by label; a start holds a process lock (Cloud Run runs one instance), so two simultaneous requests submit once.

**Files:**
- Create: `containers/api/src/trustmerge_api/pipeline_runs.py`, `containers/api/tests/test_pipeline_runs.py`
- Modify: `containers/api/src/trustmerge_api/config.py`, `models.py`, `main.py` (`Services`, `create_app`, routes), `containers/frontend/openapi.json`, `containers/frontend/src/api/schema.d.ts`, `containers/api/README.md` (Configuration, Endpoints)

**Interfaces:**
- Settings (env, default): `pipeline_template` (`TM_PIPELINE_TEMPLATE`, unset), `gcp_project` (`TM_GCP_PROJECT`, `trustmerge`), `gcp_region` (`TM_GCP_REGION`, `us-central1`), `data_bucket` (`TM_DATA_BUCKET`, `trustmerge-data`), `pipeline_sa` (`TM_PIPELINE_SA`, `tm-train@trustmerge.iam.gserviceaccount.com`), `pipeline_time_limit_minutes` (`TM_PIPELINE_TIME_LIMIT_MINUTES`, 60), `pipeline_runs_per_day` (`TM_PIPELINE_RUNS_PER_DAY`, 10), `upload_max_rows` (`TM_UPLOAD_MAX_ROWS`, 20000), `paste_max_chars` (`TM_PASTE_MAX_CHARS`, 20000), `extractions_per_hour` (`TM_EXTRACTIONS_PER_HOUR`, 30), `extract_model` (`TM_EXTRACT_MODEL`, unset).
- `pipeline_runs.py`: `RUN_ID = re.compile(r"^upload-\d{8}-\d{6}-[0-9a-f]{4}$")`; `STEPS = ("ingestion", "matching", "fusion")`; `@dataclass(frozen=True) class JobInfo(run_id: str, state: str, created: datetime, tasks: dict[str, str], error: str | None, source: str | None)` (`state` is the Vertex enum name, task names lowercased); `class PipelineBackend(Protocol)` with `list_runs(since: datetime) -> list[JobInfo]`, `get_run(run_id: str) -> JobInfo | None`, `cancel(run_id: str) -> None`, `bench_mapping() -> str`, `start(run_id: str, source: str, files: dict[str, bytes], started_from: str) -> None` (`files` keys `input/data/<source>.csv`, `input/schema_mapping.csv`; the backend copies the benchmark sources other than `source`); `RunInProgress(run_id)`, `DailyLimitReached`; `new_run_id(now: datetime, suffix: str) -> str` (Task 11's format); `is_active(job) -> bool` (QUEUED, PENDING, RUNNING, CANCELLING, PAUSED); `is_overdue(job, now, limit) -> bool`; `admit(jobs, now, limit: timedelta, per_day: int) -> None`; `run_status(job, now, limit, run_visible: bool) -> PipelineRun`.
- State mapping: queued <- QUEUED, PENDING; running <- RUNNING, CANCELLING, PAUSED, and SUCCEEDED while `runs_dir/<id>/fused.csv` is not visible (step `fusion`); succeeded <- SUCCEEDED and visible (`run_id` = id); failed <- FAILED (`reason` `the <step> step failed: <error, first 200 characters>`), CANCELLED (`stopped after the 60-minute time limit` when overdue, else `cancelled`). Current step: the first of `STEPS` whose task (name starting with the step) is not SUCCEEDED; `ingestion` when no task has started.
- `models.PipelineRun`: `id: str`, `state: Literal["queued", "running", "succeeded", "failed"]`, `step: Literal["ingestion", "matching", "fusion"] | None`, `run_id: str | None`, `source: str | None`, `reason: str | None`, `created_at: str`.
- `create_app(settings=None, *, pipelines: PipelineBackend | None = None, extractor=None)`; routes always registered.
- `POST /api/pipeline-runs` (sync `def`; multipart `file`, `source`, `mapping` = JSON object column -> attribute/`"id"`/`""`, `kind` = `csv`|`paste`, default `csv`) -> 202 `PipelineRun`; 503 `pipeline runs are not configured on this server` without a backend; 413 over 25 MB; 422 for every `UploadError`, an unparsable CSV or a `mapping` that is not a JSON object of strings; then, under the lock: list the last 24 hours, cancel overdue runs, `admit` -> 409 `A pipeline run is in progress (<id>). Try again when it finishes.` / 429 `The daily limit of 10 pipeline runs is reached. Try again tomorrow.`; then `start(run_id, source, files, "app")`.
- `GET /api/pipeline-runs/{id}` -> `PipelineRun`; 404 for an ID not matching `RUN_ID` or unknown to the backend; 503 without a backend; an overdue active run is cancelled first.

- [ ] **Step 1: Write the failing tests** (a `FakeBackend` with `jobs`, `started`, `cancelled`; `client(fake, tmp_path, **settings)` builds `create_app(Settings(...), pipelines=fake)`; `job(state, minutes_ago, tasks={})` makes a `JobInfo`):
```python
def test_start_checks_the_input_then_submits_one_run(...):
    r = c.post("/api/pipeline-runs", files={"file": ("acme.csv", b"Company,Revenue\nAcme,5\n", "text/csv")},
               data={"source": "acme", "mapping": json.dumps({"Company": "name", "Revenue": "revenue"})})
    assert r.status_code == 202 and RUN_ID.match(r.json()["id"]) and r.json()["state"] == "queued"
    ((run_id, source, files, started_from),) = fake.started
    assert (source, started_from) == ("acme", "app")
    assert set(files) == {"input/data/acme.csv", "input/schema_mapping.csv"}
    assert files["input/data/acme.csv"].decode().splitlines()[1] == "acme:1,Acme,5"
def test_a_second_run_waits_for_the_active_one(...):        # job("PIPELINE_STATE_RUNNING", 5) -> 409 "in progress", nothing started
def test_the_daily_limit_counts_the_backends_runs(...):     # 10 succeeded jobs 1-20 h old -> 429; the same jobs 25 h old -> 202
def test_an_overdue_run_is_cancelled_and_frees_the_slot(...):
    # job RUNNING 61 minutes old -> POST 202 and fake.cancelled == [old id];
    # GET old id (now CANCELLED) -> {"state": "failed", "reason": "stopped after the 60-minute time limit"}
def test_status_reports_the_step_and_failures(...):
    # RUNNING, tasks {"ingestion": "SUCCEEDED", "matching": "RUNNING"} -> running/matching
    # FAILED, tasks {"ingestion": "SUCCEEDED", "matching": "FAILED"}, error "exit 1" -> failed, reason starts "the matching step failed"
def test_status_waits_until_the_run_folder_is_visible(tmp_path, ...):
    # SUCCEEDED and no runs_dir/<id>/ -> {"state": "running", "step": "fusion", "run_id": None}
    # write_run(runs_dir, run_id=<id>) -> {"state": "succeeded", "run_id": <id>}
def test_unknown_and_malformed_ids_are_404(...):            # "upload-x" -> 404; well-formed unknown id -> 404
def test_pipeline_endpoints_answer_503_when_not_configured(...):
def test_input_problems_answer_422_before_anything_starts(...):   # bad name, mapping "[1]", CSV "a\n\"b" -> 422; fake.started == []
def test_upload_limits_answer_413_and_422(...):             # upload_max_rows=2 with 3 rows -> 422 "at most 2 rows"; 25 MB + 1 byte -> 413
```
- [ ] **Step 2: Run and see them fail.** `cd containers/api && uv run --locked pytest -q tests/test_pipeline_runs.py`. Expected: `ModuleNotFoundError: No module named 'trustmerge_api.pipeline_runs'`.
- [ ] **Step 3: Implement** the interfaces.
- [ ] **Step 4: Regenerate the contract.** `(cd containers/api && uv run --locked python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))") > "$SCRATCH/openapi.json" && cp "$SCRATCH/openapi.json" containers/frontend/openapi.json && (cd containers/frontend && npm ci && npm run gen:api)`.
- [ ] **Step 5: Run the checks.** `cd containers/api && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked pytest -q` (expected: all pass, including `test_openapi_file_matches_the_api`), then `cd containers/frontend && npm test && npm run build` (expected: pass).
- [ ] **Step 6: README:** the two endpoints (codes and fields) and the settings table rows.
- [ ] **Step 7: Commit.** `git add containers/api containers/frontend/openapi.json containers/frontend/src/api/schema.d.ts && git commit -m "API: start an upload pipeline run and report its progress, with limits from Vertex AI's run list" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 14: API Vertex AI backend and the Cloud Run deploy (phase 3)

Decided here: Cloud Run memory goes from `1Gi` to `2Gi` (the Vertex AI SDK plus a 25 MB CSV parsed in pandas); the API builds the same `aip.PipelineJob(...)` as `cli.py` but calls `.submit()` (returns at once) where `cli.py` calls `.run()` (waits).

**Files:**
- Create: `containers/api/src/trustmerge_api/vertex.py`, `containers/api/tests/test_vertex.py`
- Modify: `containers/api/pyproject.toml` (+ `google-cloud-aiplatform>=1.120.0`), `containers/api/uv.lock`, `containers/api/src/trustmerge_api/main.py` (default backend), `scripts/deploy.sh` (`api`), `README.md` (Deploy the API: the new settings, `pipelines` before `api`), `containers/api/README.md`

**Interfaces:**
- `job_info(resource: dict) -> JobInfo`: from `type(job.gca_resource).to_dict(job.gca_resource, use_integers_for_enums=False)`; `run_id` = last segment of `name`; `tasks` = `{task_name.lower(): state}` from `job_detail.task_details`; `error` = `error.message`; `source` = `labels.tm_source`.
- `class VertexBackend` (implements `PipelineBackend`; built in `create_app` when `settings.pipeline_template` is set): `list_runs` = `aiplatform.PipelineJob.list(filter=f'labels.tm_pipeline="upload" AND create_time>"{since:%Y-%m-%dT%H:%M:%SZ}"', project=..., location=...)`; `get_run` = `aiplatform.PipelineJob.get(f"projects/{project}/locations/{region}/pipelineJobs/{run_id}")`, `google.api_core.exceptions.NotFound` -> `None`; `cancel` = `.cancel()`; `bench_mapping` = `storage.Client().bucket(bucket).blob("bench/schema_mapping.csv").download_as_text()`; `start` = upload `files` under `pipeline/<run_id>/`, `copy_blob` `bench/madi/use cases/companies/base/input/data/<s>.csv` and `<s>_metadata.json` to `pipeline/<run_id>/input/data/` for the benchmark sources other than `source`, then `aiplatform.PipelineJob(display_name=f"trustmerge-upload-pipeline-{run_id}", template_path=settings.pipeline_template, pipeline_root="gs://trustmerge-data/pipeline_root", job_id=run_id, parameter_values={"run_id": run_id, "source_name": source, "started_from": started_from}, labels={"tm_pipeline": "upload", "tm_source": source, "tm_started_from": started_from}, enable_caching=False, project=..., location=...).submit(service_account=settings.pipeline_sa)`.
- `scripts/deploy.sh api`: tag from `image_tag`; refuses with `No pipeline template for <tag>: run scripts/deploy.sh pipelines first` unless `gcloud storage ls gs://$RUNS_BUCKET/pipeline/templates/<tag>.yaml` succeeds; adds `TM_PIPELINE_TEMPLATE=gs://$RUNS_BUCKET/pipeline/templates/<tag>.yaml,TM_GCP_PROJECT=$PROJECT,TM_GCP_REGION=$REGION,TM_DATA_BUCKET=$RUNS_BUCKET,TM_PIPELINE_SA=tm-train@$PROJECT.iam.gserviceaccount.com` to `--set-env-vars`; `--memory 2Gi`.

- [ ] **Step 1: Write the failing tests:**
```python
def test_job_info_reads_state_tasks_and_source():
    info = vertex.job_info({"name": "projects/1/locations/us-central1/pipelineJobs/upload-20261111-153012-ab12",
        "state": "PIPELINE_STATE_RUNNING", "create_time": "2026-11-11T15:30:12Z", "labels": {"tm_source": "acme"},
        "job_detail": {"task_details": [{"task_name": "Ingestion", "state": "SUCCEEDED"}, {"task_name": "Matching", "state": "RUNNING"}]}})
    assert (info.run_id, info.state, info.source) == ("upload-20261111-153012-ab12", "PIPELINE_STATE_RUNNING", "acme")
    assert info.tasks == {"ingestion": "SUCCEEDED", "matching": "RUNNING"}
    assert info.created == datetime(2026, 11, 11, 15, 30, 12, tzinfo=UTC)

def test_start_writes_the_work_folder_and_submits_without_caching(monkeypatch):
    # fake storage.Client records uploads/copies; fake aiplatform.PipelineJob records kwargs and submit kwargs
    backend.start(RID, "acme", {"input/data/acme.csv": b"x", "input/schema_mapping.csv": b"y"}, "app")
    assert uploads == {f"pipeline/{RID}/input/data/acme.csv", f"pipeline/{RID}/input/schema_mapping.csv"}
    assert len(copies) == 6
    assert job["enable_caching"] is False and job["job_id"] == RID
    assert job["template_path"] == "gs://trustmerge-data/pipeline/templates/abc123def456.yaml"
    assert submit == {"service_account": "tm-train@trustmerge.iam.gserviceaccount.com"}

def test_replacing_forbes_does_not_copy_the_benchmark_forbes(monkeypatch):
    backend.start(RID, "forbes", files, "app")
    assert not any(c.endswith(("/forbes.csv", "/forbes_metadata.json")) for c in copies)
```
- [ ] **Step 2: Run and see them fail.** `cd containers/api && uv add "google-cloud-aiplatform>=1.120.0" && uv run --locked pytest -q tests/test_vertex.py`. Expected: `ModuleNotFoundError: No module named 'trustmerge_api.vertex'`.
- [ ] **Step 3: Implement** `vertex.py`, the default backend and the deploy changes.
- [ ] **Step 4: Run the API checks.** `cd containers/api && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked pytest -q` and `bash -n scripts/deploy.sh`. Expected: all pass.
- [ ] **Step 5: Commit.** `git add containers/api scripts/deploy.sh README.md && git commit -m "API: Vertex AI backend for upload runs; deploy with the pipeline template of the same commit" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 6 (cloud).** `scripts/deploy.sh pipelines && scripts/deploy.sh api` (expected: `Service [trustmerge-api] revision [...] has been deployed and is serving 100 percent of traffic`). Then `URL=$(scripts/deploy.sh url)` and `curl -sS -F file=@docs/evidence/ms3-pipelines/sample_upload.csv -F source=sample_upload -F 'mapping={"ref":"id","company_name":"name","hq_city":"city","country":"country","sector":"industry","founded_year":"founded","revenue_usd":"revenue","ceo":"keypeople"}' "$URL/api/pipeline-runs"`. Expected: `{"id":"upload-...","state":"queued",...}`. The same command again at once: HTTP 409 `A pipeline run is in progress`. `curl -sS "$URL/api/pipeline-runs/<id>"` every minute: `running` with step `ingestion`, then `matching`, then `fusion`, then `succeeded` with `run_id`. A 403 in `scripts/deploy.sh logs` names a missing role: Farzin reruns the owner script with it.

### Task 15: Run list marks added sources; the default run skips them (phase 3)

Decided here: the default-run rule skips every run with an `added_source`, from the app or the terminal.

**Files:**
- Modify: `containers/api/src/trustmerge_api/models.py` (`RunInfo` + `added_source: str | None = None`, `started_from: Literal["app", "terminal"] | None = None`), `main.py` (`run_info`, 114-126), `containers/api/README.md` (run folder contract), `containers/frontend/openapi.json`, `src/api/schema.d.ts`, `containers/frontend/src/utils/runs.ts`
- Test: `containers/api/tests/test_runs.py`, `containers/frontend/src/utils/runs.test.ts`

**Interfaces:**
- API: `added_source` = `run.json`'s value when it is a string matching the source-name rule, else `None`; `started_from` when it is `app` or `terminal`, else `None` (a malformed value never makes the run invalid).
- `defaultRun(runs)`: among runs without `added_source`, the newest non-sample run, else the first such run, else `undefined`. `runLabel(run)`: `${method} · ${run_id}` + ` · adds ${added_source}` + ` (from the app)` when `started_from === "app"` + ` (sample)` as today.

- [ ] **Step 1: Write the failing tests.** API: `test_run_list_shows_the_added_source` (a run whose `run.json` has `"added_source": "acme", "started_from": "app"` lists both; a run without them lists `None`; `"started_from": 5` lists `None`). Frontend:
```ts
const upload = { run_id: "upload-20261111-153012-ab12", method: "Fusion calibrated", created_at: "2026-11-11T15:45:00+00:00",
                 is_sample: false, added_source: "acme", started_from: "app" as const };
it("never opens a run that added a source by default", () => {
  expect(defaultRun([sample, older, newer, upload])).toBe(newer);
  expect(defaultRun([sample, upload])).toBe(sample);
});
it("labels runs that added a source", () => {
  expect(runLabel(upload)).toBe("Fusion calibrated · upload-20261111-153012-ab12 · adds acme (from the app)");
});
```
- [ ] **Step 2: Run and see them fail.** `cd containers/api && uv run --locked pytest -q tests/test_runs.py -k added_source` (expected: `KeyError: 'added_source'`); `cd containers/frontend && npm test -- src/utils/runs.test.ts` (expected: the upload run is returned).
- [ ] **Step 3: Implement** both sides; regenerate the contract with Task 13 step 4's commands.
- [ ] **Step 4: Run the checks.** API: ruff + `uv run --locked pytest -q`; frontend: `npm test && npm run build`. Expected: all pass.
- [ ] **Step 5: Commit.** `git add containers/api containers/frontend && git commit -m "Runs that added a source are labelled and never the app's default" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 16: The app starts a run from an uploaded CSV (phase 3)

**Files:**
- Create: `containers/frontend/src/utils/pipeline.ts`, `pipeline.test.ts`, `src/components/RunPipeline.tsx`, `src/components/RunPipeline.test.tsx`
- Modify: `src/api/client.ts` (`PipelineRun` type, `startPipelineRun`, `pipelineRun`), `src/api/client.test.ts`, `src/components/SourceUpload.tsx` (`onPreview(preview, file)`), `src/pages/SourcesPage.tsx` (choices state; preview table via `PreviewMapping`; `RunPipelinePanel` below it; on start set `?pipeline=<id>`), `src/styles.css`

**Interfaces:**
- `api.startPipelineRun({ file, filename, source, mapping, kind }: { file: Blob; filename: string; source: string; mapping: Record<string, string>; kind: "csv" | "paste" }) => Promise<PipelineRun>`: `POST /api/pipeline-runs`, FormData `file` (with `filename`), `source`, `mapping` (JSON), `kind`. `api.pipelineRun(id) => Promise<PipelineRun>`.
- `pipeline.ts`: `PUBLIC_NOTICE = "Runs are public. Don't add private data."`; `initialChoices(preview: SourcePreview): Record<string, string>` (suggested attribute or `""`); `mappingProblems(choices, titleOf: (name: string) => string): string[]` (`"Map a column to Name."`, `"Revenue is chosen for two columns."`); `sourceNameFromFile(filename: string): string` (lowercase, other characters to `_`, runs collapsed, trimmed, at most 40, `"upload"` when empty); `sourceNameProblem(name: string, kind: "csv" | "paste"): string | undefined` (the API's rule).
- `RunPipeline.tsx`: `PreviewMapping({ preview, choices, attributes, onChange })` (one `<select aria-label="Attribute for <column>">` per column: `""` not mapped, `id` Record ID, then each attribute); `RunPipelinePanel({ source, onSourceChange, problems, busy, error, onStart, buttonText })` (name input, `PUBLIC_NOTICE`, problems list, the button disabled while `problems.length || busy`). Button text for CSV: `Run the pipeline with this source`.

- [ ] **Step 1: Write the failing tests:**
```ts
it("starts from the suggested mapping", () =>
  expect(initialChoices(preview)).toEqual({ Company: "name", Sales: "revenue", Notes: "" }));
it("names what the mapping lacks", () => {
  expect(mappingProblems({ Sales: "revenue" }, title)).toEqual(["Map a column to Name."]);
  expect(mappingProblems({ A: "name", B: "revenue", C: "revenue" }, title)).toEqual(["Revenue is chosen for two columns."]);
});
it("derives a valid source name from the file", () => {
  expect(sourceNameFromFile("Acme Companies (2025).csv")).toBe("acme_companies_2025");
  expect(sourceNameFromFile("--.csv")).toBe("upload");
});
it("applies the API's name rule", () => {
  expect(sourceNameProblem("forbes", "paste")).toMatch(/another name/);
  expect(sourceNameProblem("a__b", "csv")).toBeDefined();
  expect(sourceNameProblem("schema_mapping", "csv")).toBeDefined();
  expect(sourceNameProblem("forbes", "csv")).toBeUndefined();
});
// RunPipeline.test.tsx, renderToStaticMarkup:
it("shows the suggested attribute selected", () => expect(html(<PreviewMapping ... />)).toContain('<option value="revenue" selected="">'));
it("warns that runs are public and blocks a run with problems", () => {
  expect(html(<RunPipelinePanel problems={["Map a column to Name."]} ... />)).toContain("Runs are public. Don&#x27;t add private data.");
  expect(html(...)).toMatch(/<button[^>]*disabled=""[^>]*>Run the pipeline with this source/);
});
// client.test.ts:
it("posts the file, name, mapping and kind", async () => {
  const fetchMock = mockFetch(202, { id: "upload-20261111-153012-ab12", state: "queued" });
  await api.startPipelineRun({ file: new Blob(["a"]), filename: "acme.csv", source: "acme", mapping: { Company: "name" }, kind: "csv" });
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/pipeline-runs");
  const body = init.body as FormData;
  expect([body.get("source"), body.get("mapping"), body.get("kind")]).toEqual(["acme", '{"Company":"name"}', "csv"]);
});
```
- [ ] **Step 2: Run and see them fail.** `cd containers/frontend && npm test`. Expected: `Failed to resolve import "./pipeline"` and `api.startPipelineRun is not a function`.
- [ ] **Step 3: Implement** the interfaces and wire them into `SourcesPage` (the preview's "Target attribute" column becomes `PreviewMapping` when the preview is selected).
- [ ] **Step 4: Run the checks.** `cd containers/frontend && npm test && npm run build`. Expected: pass.
- [ ] **Step 5: Commit.** `git add containers/frontend && git commit -m "App: choose the mapping and start a pipeline run from an uploaded CSV" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

### Task 17: The progress panel opens the new run (phase 3)

Decided here: the local app reaches the Cloud Run API through the existing Vite proxy setting, `VITE_API_PROXY=https://trustmerge-api-587577989771.us-central1.run.app npm run dev` (no nginx change).

**Files:**
- Create: `containers/frontend/src/components/PipelineProgress.tsx`, `PipelineProgress.test.tsx`
- Modify: `src/utils/pipeline.ts`, `pipeline.test.ts`, `src/pages/SourcesPage.tsx` (render the panel when `?pipeline=` is set; on success `navigate(runPagePath(run_id, "review"))`), `containers/frontend/README.md` (Sources screen: running a pipeline; against Cloud Run), `README.md` (app section; Milestone 3 evidence links)
- Create (user): screenshots in `docs/evidence/ms3-pipelines/`

**Interfaces:**
- `POLL_MS = 5000`; `isFinished(run: PipelineRun): boolean`; `progressSteps(run: PipelineRun): { name: "Queued" | "Ingestion" | "Matching" | "Fusion"; state: "done" | "current" | "waiting" | "failed" }[]`.
- `PipelineProgressView({ run })` (`<ol aria-label="Pipeline progress">`, reason in `role="alert"` when failed, link `Open the run` to `runPagePath(run.run_id, "review")` when succeeded); `PipelineProgress({ id, onDone })` polls `api.pipelineRun(id)` with `setTimeout(POLL_MS)` until finished, then calls `onDone(run_id)` once.

- [ ] **Step 1: Write the failing tests:**
```ts
const base = { id: "upload-20261111-153012-ab12", run_id: null, source: "acme", reason: null, created_at: "2026-11-11T15:30:12Z" };
it("marks the steps", () => {
  expect(progressSteps({ ...base, state: "queued", step: null }).map((s) => s.state)).toEqual(["current", "waiting", "waiting", "waiting"]);
  expect(progressSteps({ ...base, state: "running", step: "matching" }).map((s) => s.state)).toEqual(["done", "done", "current", "waiting"]);
  expect(progressSteps({ ...base, state: "failed", step: "matching", reason: "x" }).map((s) => s.state)).toEqual(["done", "done", "failed", "waiting"]);
  expect(progressSteps({ ...base, state: "succeeded", step: null, run_id: base.id }).every((s) => s.state === "done")).toBe(true);
});
it("shows why a run failed, and a link to a finished run", () => {
  expect(html(<PipelineProgressView run={{ ...base, state: "failed", step: "matching", reason: "the matching step failed" }} />))
    .toMatch(/role="alert"[^>]*>[^<]*the matching step failed/);
  expect(html(<MemoryRouter><PipelineProgressView run={{ ...base, state: "succeeded", step: null, run_id: base.id }} /></MemoryRouter>))
    .toContain(`href="/runs/${base.id}/review"`);
});
```
- [ ] **Step 2: Run and see them fail.** `cd containers/frontend && npm test`. Expected: `progressSteps is not a function` / missing module.
- [ ] **Step 3: Implement** the interfaces and the page wiring.
- [ ] **Step 4: Run the checks.** `cd containers/frontend && npm test && npm run build`, and the types check: `npm exec --no -- openapi-typescript openapi.json --output "$SCRATCH/schema.d.ts" >/dev/null && diff -u src/api/schema.d.ts "$SCRATCH/schema.d.ts"`. Expected: pass, no diff.
- [ ] **Step 5: Commit.** `git add containers/frontend README.md && git commit -m "App: follow a pipeline run and open it when it finishes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 6 (user: Farzin, with the Task 14 deploy live).** `cd containers/frontend && VITE_API_PROXY=https://trustmerge-api-587577989771.us-central1.run.app npm run dev`, open http://localhost:5173, upload `docs/evidence/ms3-pipelines/sample_upload.csv`, change one attribute, keep the name `sample_upload`, press "Run the pipeline with this source". Expected: the panel walks Queued, Ingestion, Matching, Fusion in about 10-15 minutes, then the review page of `upload-...` opens; the run picker labels it `adds sample_upload (from the app)`; reloading `/` still opens the previous default run. Screenshots: `app-upload-mapping.png`, `app-upload-progress.png`, `app-upload-review.png`, and `upload-pipeline-app.png` (the run in Agent Platform > Pipelines).
- [ ] **Step 7: Commit the evidence.** `git add docs/evidence/ms3-pipelines && git commit -m "Evidence: a CSV upload from the app, run on Agent Platform" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`

**Checkpoint (end of phase 3):** shippable on its own: from the app, a CSV becomes a reviewable run, within the public limits.

## Phase 4: paste mode (dropped first)

### Task 18: Paste an excerpt (phase 4)

Decided here: extraction uses `gemini-2.5-flash` through `google-genai` with a JSON response schema; each value's source sentence stays in the browser's confirmation table and is never sent to the pipeline; values whose sentence is not in the excerpt (whitespace collapsed) are dropped and counted; the pasted rows go through `POST /api/pipeline-runs` as a CSV with an identity mapping and `kind=paste`.

**Files:**
- Create: `containers/api/src/trustmerge_api/extract.py`, `containers/api/tests/test_extract.py`, `containers/frontend/src/components/PasteExcerpt.tsx`, `PasteExcerpt.test.tsx`
- Modify: API `pyproject.toml` (+ `google-genai>=1.0`), `uv.lock`, `models.py` (`ExtractRequest`, `ExtractedValue`, `ExtractedCompany`, `Extraction`), `main.py` (route; `Services.extractor`, `Services.extract_limit`), `scripts/deploy.sh` (`TM_EXTRACT_MODEL=gemini-2.5-flash`), `containers/api/README.md`; frontend `openapi.json`, `schema.d.ts`, `src/api/client.ts` (`extractSources`), `src/utils/pipeline.ts` (`rowsToCsv`), `pipeline.test.ts`, `src/pages/SourcesPage.tsx` (tabs `Upload a CSV` / `Paste an excerpt`), `containers/frontend/README.md`, `README.md`

**Interfaces:**
- `POST /api/sources/extract` JSON `{"text": str}` -> `Extraction {companies: list[ExtractedCompany], dropped_values: int}`, `ExtractedCompany {values: dict[str, ExtractedValue]}`, `ExtractedValue {value: str, quote: str}`; 413 over `paste_max_chars`; 429 `Too many extractions this hour; try again later.` over `extractions_per_hour`; 503 without `TM_EXTRACT_MODEL`; 502 when Gemini fails. Nothing is saved.
- `extract.py`: `response_schema(attributes: list[str]) -> dict` (array of companies; each attribute an object `{value, quote}`; `keypeople.value` an array of strings); `parse_extraction(raw_json: str, excerpt: str, attributes: list[str]) -> tuple[list[ExtractedCompany], int]` (drops values whose quote is not in the excerpt, drops companies without a name, joins key people with `"; "`); `GeminiExtractor(project, location, model, client=None)` with `__call__(text) -> str` = `client.models.generate_content(model=model, contents=PROMPT + text, config={"response_mime_type": "application/json", "response_schema": ..., "temperature": 0}).text` (client `genai.Client(vertexai=True, project=..., location=...)`); `HourlyLimit(n: int, clock=time.monotonic).take() -> bool`.
- Frontend: `api.extractSources(text: string) => Promise<Extraction>`; `rowsToCsv(rows: Record<string, string>[], attributes: string[]): string` (header = attributes, RFC 4180 quoting, `\n` line ends); `PasteExcerptTable({ rows, quotes, onEdit, onRemove })` (one input per attribute, the quote under each value, a `Remove` button per row); `PasteExcerpt` (textarea `maxLength={20000}`, `Extract companies`, the table, source name defaulting to `pasted_<yyyymmdd>`, `RunPipelinePanel` with button text `Run the pipeline with these rows`, then `startPipelineRun({ file: new Blob([rowsToCsv(...)]), filename: `${source}.csv`, source, mapping: identity over the attributes that have a value, kind: "paste" })` and the same `?pipeline=` progress).

- [ ] **Step 1: Write the failing tests.** API:
```python
EXCERPT = "Acme Robotics, founded in 1999 in Boston, makes warehouse robots. Its CEO is Jane Doe."
def test_extract_returns_rows_with_their_sentences(...):            # fake extractor returns canned JSON
    r = c.post("/api/sources/extract", json={"text": EXCERPT})
    assert r.json()["companies"][0]["values"]["name"] == {"value": "Acme Robotics", "quote": "Acme Robotics, founded in 1999 in Boston, makes warehouse robots."}
def test_values_whose_sentence_is_not_in_the_excerpt_are_dropped():
    companies, dropped = extract.parse_extraction(json.dumps([{"name": {"value": "Acme Robotics", "quote": "Acme Robotics, founded in 1999"},
        "revenue": {"value": "5000000", "quote": "Revenue was $5 million."}}]), EXCERPT, ATTRIBUTES)
    assert "revenue" not in companies[0].values and dropped == 1
def test_key_people_are_joined_with_semicolons():
    companies, _ = extract.parse_extraction(json.dumps([{"name": {"value": "Acme Robotics", "quote": "Acme Robotics"},
        "keypeople": {"value": ["Jane Doe", "John Smith, Jr."], "quote": "Its CEO is Jane Doe."}}]), EXCERPT, ATTRIBUTES)
    assert companies[0].values["keypeople"].value == "Jane Doe; John Smith, Jr."
def test_extract_limits(...):   # 20,001 characters -> 413; extractions_per_hour=2: third call -> 429; no TM_EXTRACT_MODEL -> 503
def test_gemini_is_asked_for_json_with_the_schema():
    # fake client records generate_content kwargs: model "gemini-2.5-flash", config response_mime_type "application/json", temperature 0
```
Frontend:
```ts
it("writes rows as CSV that ingestion reads back whole", () =>
  expect(rowsToCsv([{ name: "Acme, Inc.", keypeople: 'Jane Doe; John "JJ" Smith' }], ["name", "keypeople"]))
    .toBe('name,keypeople\n"Acme, Inc.","Jane Doe; John ""JJ"" Smith"\n'));
it("shows each value with its sentence and a way to remove the row", () => {
  const out = html(<PasteExcerptTable rows={[{ name: "Acme Robotics" }]} quotes={[{ name: "Acme Robotics, founded in 1999" }]} ... />);
  expect(out).toContain("Acme Robotics, founded in 1999");
  expect(out).toMatch(/<button[^>]*>Remove<\/button>/);
});
```
- [ ] **Step 2: Run and see them fail.** `cd containers/api && uv add "google-genai>=1.0" && uv run --locked pytest -q tests/test_extract.py` (expected: `ModuleNotFoundError: No module named 'trustmerge_api.extract'`); `cd containers/frontend && npm test` (expected: `rowsToCsv` missing).
- [ ] **Step 3: Implement** both sides; regenerate the contract with Task 13 step 4's commands.
- [ ] **Step 4: Run the checks.** API ruff + `uv run --locked pytest -q`; frontend `npm test && npm run build` and the types diff from Task 17 step 4. Expected: all pass.
- [ ] **Step 5: Commit.** `git add containers/api containers/frontend scripts/deploy.sh README.md && git commit -m "Paste an excerpt: Gemini extracts companies, the person confirms them, the pipeline runs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`
- [ ] **Step 6 (cloud).** `scripts/deploy.sh pipelines && scripts/deploy.sh api`; `curl -sS -H 'Content-Type: application/json' -d '{"text":"<a short news paragraph naming two companies>"}' "$(scripts/deploy.sh url)/api/sources/extract"`. Expected: JSON with two companies, each value with a sentence from the paragraph.
- [ ] **Step 7 (user: Farzin).** In the local app (Task 17 step 6 command), open "Paste an excerpt", paste a paragraph about two or three companies, fix or remove a row, keep the suggested name, run. Expected: the run opens for review with the pasted rows as source `pasted_<date>`. Screenshots `app-paste-confirm.png` and `app-paste-review.png` into `docs/evidence/ms3-pipelines/`; then `git add docs/evidence/ms3-pipelines && git commit -m "Evidence: a pasted excerpt run from the app" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

**Checkpoint (end of phase 4):** everything in the spec's "Done when". Open the PR against `farzingkh/ms3-run-threshold`; Niloofar reviews Tasks 4 and 10, Andrew (or Farzin in his place) Tasks 8 and 9.
