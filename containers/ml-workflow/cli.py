"""TrustMerge ML workflow: Kubeflow pipelines that run the team's containers on Agent Platform (Vertex AI).

Laid out like the course's ml-workflow (dlops-io/ml-workflow, src/workflow): this file holds the container
components, the pipelines and one flag per pipeline; each flag compiles its pipeline to compiled/<name>.yaml and
submits it to Agent Platform Pipelines, running as tm-train.

    python cli.py --training_pipeline          ingestion, matching, fusion (tuned), features, then a Vertex AI
                                               custom training job on the fusion image, logged in W&B, then the
                                               validation gate (fusion-gate) and, if it accepts the model, promote
    python cli.py --ingestion | --matching | --fusion | --features | --training | --gate | --promote
                  [--work_id train-<stamp>]
                                               one step of the training pipeline as a pipeline of its own
    python cli.py --upload_pipeline --csv FILE --source NAME [--mapping FILE]
                                               add a source: ingestion, matching, fusion (calibrated) on the three
                                               benchmark sources plus this one; the run lands in runs/upload-...
    python cli.py --local_commands --template FILE --run_id ID --source_name NAME [--started_from terminal]
                                               print the docker commands that rerun a compiled upload pipeline locally
    python cli.py --smoke --image <image>      one step that lists runs/ and writes a file through the /gcs/ mount
Every flag takes --compile_only (write the YAML, submit nothing) and --tag (the images' tag, default $IMAGE_TAG).

The steps share files through the Cloud Storage mount Agent Platform gives containers (/gcs/<bucket>/), not KFP
artifacts, so their order is set with .after() and caching is off (a cached step would write nothing).
"""

import argparse
import csv
import io
import json
import os
import random
import re
import secrets
import shlex
import string
import types
from datetime import UTC, datetime
from pathlib import Path

import google.cloud.aiplatform as aip
import yaml
from kfp import compiler, dsl

from model import model_training
from promote import promote_model

GCP_PROJECT = os.environ.get("GCP_PROJECT", "trustmerge")
GCP_REGION = os.environ.get("GCP_REGION", "us-central1")
GCS_BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", "trustmerge-data")
GCS_SERVICE_ACCOUNT = os.environ.get("GCS_SERVICE_ACCOUNT", "tm-train@trustmerge.iam.gserviceaccount.com")
PIPELINE_ROOT = "gs://trustmerge-data/pipeline_root"
REGISTRY = "us-central1-docker.pkg.dev/trustmerge/trustmerge"
IMAGE_TAG = os.environ.get("IMAGE_TAG")

# The benchmark files ingestion and fusion read, uploaded once by `scripts/deploy.sh bench`
BENCH = "/gcs/trustmerge-data/bench/madi"
BENCH_INPUT = f"{BENCH}/use cases/companies/base/input"
BENCH_MAPPING = "/gcs/trustmerge-data/bench/schema_mapping.csv"
SCHEMA = f"{BENCH_INPUT}/schemamatching/target_schema.json"
# MaDI's labelled pairs: matching only counts how many of the validation ones each stage keeps, in its log
LABELS = f"{BENCH_INPUT}/entitymatching"
# Per-run work folders, and the model folders the training job writes
WORK = "/gcs/trustmerge-data/pipeline"
MODELS = "/gcs/trustmerge-models"
# Matching's saved Splink models, one folder per pair of sources and key: a pair whose sources, schema and settings
# are unchanged is scored with its saved model instead of trained again (containers/matching, --model-store)
MATCHING_MODELS = f"{MODELS}/matching"
# Matching's step: DuckDB uses every core for the u values (about 4x faster on 4 cores than on 1), and --workers 0
# trains the pairs at once, each large one peaking at about 8 GiB (12 GiB for the benchmark's three together)
MATCHING_CPU, MATCHING_MEMORY = "16", "32G"
# Every container step runs under `timeout`: KFP on Agent Platform has no time limit per task
TIME_LIMIT = "3600"
# W&B: the job gets the secret's name, never the key (fusion reads it when the run starts)
WANDB_SECRET = "projects/trustmerge/secrets/wandb-api-key/versions/latest"
WANDB_ENTITY = "niloofar_karimi-harvard-university"
WANDB_PROJECT = "trustmerge"
TRAIN_MACHINE = "n1-standard-4"  # CPU: the model is a logistic regression
# The confidence model in use: the training pipeline's Promote step names a model the gate accepted in
# gs://trustmerge-models/current.json (promote.py). Model folders are never changed after training, so a step
# resolves current.json to /gcs/trustmerge-models/<model> when it starts (CURRENT_MODEL in its arguments,
# RESOLVE_CURRENT): the upload pipeline's calibrated fusion, and the gate, as the model a new one has to beat
CURRENT_POINTER = f"{MODELS}/current.json"
CURRENT_MODEL = "@CURRENT_MODEL@"
# The model in use while current.json does not exist yet (before the first promotion). Trained by
# train-20261111-051511 on the three-stage matcher's clusters with one record per source. No threshold meets any
# tolerance (lowest error bound 5.7%), so upload runs on it accept nothing and every value goes to review (see the
# README)
UPLOAD_MODEL = "20261111-051511_tuned_validation_pipeline__logreg"
RUNS = "/gcs/trustmerge-data/runs"
BENCHMARK_SOURCES = ("forbes", "dbpedia", "fullcontact")
BENCH_DATA_PREFIX = "bench/madi/use cases/companies/base/input/data"

# The smoke step: Agent Platform mounts Cloud Storage at /gcs/<bucket>/, which the pipelines use to share files;
# it reads both buckets (fusion reads the model folders, the training job writes one) and writes to the data bucket
SMOKE = (
    "set -e; ls /gcs/trustmerge-data/runs; ls /gcs/trustmerge-models; "
    "mkdir -p /gcs/trustmerge-data/pipeline/smoke; "
    'date -u +%Y-%m-%dT%H:%M:%SZ | tee "/gcs/trustmerge-data/pipeline/smoke/$(hostname).txt"'
)


# Run as `sh -c RESOLVE_CURRENT resolve-current <current.json> <models root> <fallback model> <command...>`: replaces
# each CURRENT_MODEL argument of the command with the folder current.json names (the fallback model while there is
# no current.json), then runs the command. A current.json it cannot read, a bad model name or a folder without
# model.json stops the step (exit 2) instead of falling back
RESOLVE_CURRENT = r"""pointer=$1 root=$2 fallback=$3; shift 3
model=$(python3 -c 'import json, re, sys
from pathlib import Path
pointer = Path(sys.argv[1])
model = json.loads(pointer.read_text())["model"] if pointer.exists() else sys.argv[2]
if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", model):
    sys.exit(f"{pointer}: not a model folder name: {model!r}")
print(model)' "$pointer" "$fallback") || exit 2
dir="$root/$model"
if [ ! -f "$dir/model.json" ]; then echo "$dir has no model.json" >&2; exit 2; fi
echo "current model: $dir" >&2
n=$#
while [ "$n" -gt 0 ]; do
  arg=$1; shift; n=$((n - 1))
  if [ "$arg" = @CURRENT_MODEL@ ]; then arg=$dir; fi
  set -- "$@" "$arg"
done
exec "$@"
"""


def with_current_model(args: list[str]) -> list[str]:
    """A container's arguments that run `args` with CURRENT_MODEL resolved through current.json (RESOLVE_CURRENT)."""
    return ["sh", "-c", RESOLVE_CURRENT, "resolve-current", CURRENT_POINTER, MODELS, UPLOAD_MODEL, *args]


def generate_uuid(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def compile_pipeline(pipeline_func, name: str) -> Path:
    """Compile a pipeline to compiled/<name>.yaml (relative to the working folder)."""
    path = Path("compiled") / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    compiler.Compiler().compile(pipeline_func, package_path=str(path))
    return path


def submit(
    path: Path,
    display_name: str,
    job_id: str | None = None,
    parameter_values: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
) -> None:
    """Run a compiled pipeline on Agent Platform as tm-train, with caching off, and wait for it."""
    aip.init(project=GCP_PROJECT, location=GCP_REGION, staging_bucket=f"gs://{GCS_BUCKET_NAME}")
    job = aip.PipelineJob(
        display_name=display_name,
        template_path=str(path),
        pipeline_root=PIPELINE_ROOT,
        job_id=job_id,
        parameter_values=parameter_values,
        labels=labels,
        enable_caching=False,
    )
    job.run(service_account=GCS_SERVICE_ACCOUNT)


def image(name: str, tag: str) -> str:
    return f"{REGISTRY}/{name}:{tag}"


def steps(tag: str) -> types.SimpleNamespace:
    """The container components, on the team's images with this tag. Each runs its image's entrypoint."""

    @dsl.container_component
    def ingestion(data_dir: str, mapping: str, output_dir: str):
        return dsl.ContainerSpec(
            image=image("ingestion", tag),
            command=[],
            args=[
                "timeout",
                TIME_LIMIT,
                "python",
                "cli.py",
                "--input-dir",
                BENCH_INPUT,
                "--data-dir",
                data_dir,
                "--mapping",
                mapping,
                "--output-dir",
                output_dir,
            ],
        )

    @dsl.container_component
    def matching(normalized_dir: str, out_dir: str):
        return dsl.ContainerSpec(
            image=image("matching", tag),
            command=[],
            args=[
                "timeout",
                TIME_LIMIT,
                "python",
                "cli.py",
                "--normalized-dir",
                normalized_dir,
                "--schema",
                SCHEMA,
                "--labels-dir",
                LABELS,
                "--out-dir",
                out_dir,
                "--model-store",
                MATCHING_MODELS,
                "--wandb",
                "--workers",
                "0",
            ],
        )

    @dsl.container_component
    def fusion_tuned(normalized_dir: str, matching_dir: str, out_root: str, run_id: str):
        return dsl.ContainerSpec(
            image=image("fusion", tag),
            command=[],
            args=[
                "timeout",
                TIME_LIMIT,
                "fusion-run",
                "--method",
                "tuned",
                "--split",
                "validation",
                "--clusters",
                "pipeline",
                "--bench",
                BENCH,
                "--normalized-dir",
                normalized_dir,
                "--membership",
                f"{matching_dir}/membership.csv",
                "--pairs",
                f"{matching_dir}/pairs.csv",
                "--out-root",
                out_root,
                "--run-id",
                run_id,
            ],
        )

    @dsl.container_component
    def features(run_dir: str):
        return dsl.ContainerSpec(
            image=image("fusion", tag),
            command=[],
            args=["timeout", TIME_LIMIT, "fusion-features", "--run", run_dir, "--bench", BENCH],
        )

    @dsl.container_component
    def fusion_calibrated(
        normalized_dir: str, matching_dir: str, run_id: str, source_name: str, started_from: str
    ):
        return dsl.ContainerSpec(
            image=image("fusion", tag),
            command=[],
            args=with_current_model(
                [
                    "timeout",
                    TIME_LIMIT,
                    "fusion-run",
                    "--method",
                    "calibrated",
                    "--model",
                    CURRENT_MODEL,
                    "--split",
                    "validation",
                    "--clusters",
                    "pipeline",
                    "--bench",
                    BENCH,
                    "--normalized-dir",
                    normalized_dir,
                    "--membership",
                    f"{matching_dir}/membership.csv",
                    "--pairs",
                    f"{matching_dir}/pairs.csv",
                    "--out-root",
                    RUNS,
                    "--run-id",
                    run_id,
                    "--added-source",
                    source_name,
                    "--started-from",
                    started_from,
                ]
            ),
        )

    @dsl.container_component
    def gate(candidate_dir: str):
        # The validation gate (fusion-gate, in the fusion image; its interface is in the README, "Validation
        # gate"): exits 0 and writes decision "deploy" to <candidate>/gate.json when the new model passes every
        # check against the current one; exits 1 with decision "reject" otherwise, which fails this step, so
        # Promote does not run
        return dsl.ContainerSpec(
            image=image("fusion", tag),
            command=[],
            args=with_current_model(
                [
                    "timeout",
                    TIME_LIMIT,
                    "fusion-gate",
                    "--candidate",
                    candidate_dir,
                    "--current",
                    CURRENT_MODEL,
                    "--out",
                    f"{candidate_dir}/gate.json",
                ]
            ),
        )

    return types.SimpleNamespace(
        ingestion=ingestion,
        matching=matching,
        fusion_tuned=fusion_tuned,
        features=features,
        fusion_calibrated=fusion_calibrated,
        gate=gate,
    )


def configure(task, name: str, tag: str, cpu: str = "4", memory: str = "16G"):
    """Name a step, size it, record the commit, and turn caching off."""
    return (
        task.set_display_name(name)
        .set_cpu_limit(cpu)
        .set_memory_limit(memory)
        .set_env_variable("GIT_SHA", tag)
        .set_caching_options(False)
    )


def with_wandb(task):
    """W&B settings for a step that logs to it itself (matching): the secret's name, never the key, which the step
    reads from Secret Manager as tm-train when it starts."""
    return (
        task.set_env_variable("WANDB_ENTITY", WANDB_ENTITY)
        .set_env_variable("WANDB_PROJECT", WANDB_PROJECT)
        .set_env_variable("WANDB_API_KEY_SECRET", WANDB_SECRET)
    )


def new_stamp(now: datetime | None = None) -> str:
    """A training run's stamp, to the second, so two runs started in the same minute don't collide."""
    return f"{(now or datetime.now(UTC)):%Y%m%d-%H%M%S}"


def training_paths(stamp: str) -> dict[str, str]:
    """The training run's work folder, fusion run and model folder (stamp: %Y%m%d-%H%M%S, UTC)."""
    work = f"{WORK}/train-{stamp}"
    run_id = f"{stamp}_tuned_validation_pipeline"
    return {
        "job_id": f"train-{stamp}",
        "work": work,
        "normalized": f"{work}/normalized",
        "matching": f"{work}/matching",
        "runs": f"{work}/runs",
        "run_id": run_id,
        "run_dir": f"{work}/runs/{run_id}",
        "model_dir": f"{MODELS}/{run_id}__logreg",
    }


def gs_url(path: str) -> str:
    """A /gcs/<bucket>/... mount path as the gs://<bucket>/... URL it stands for."""
    if not path.startswith("/gcs/"):
        raise ValueError(f"{path} is not under the /gcs/ mount")
    return "gs://" + path.removeprefix("/gcs/")


def write_run_record(folder: Path, stamp: str) -> dict[str, str]:
    """Write <folder>/training_run.json: the training run's job ID and where its model, gate decision and the
    current-model pointer are, as gs:// URLs."""
    p = training_paths(stamp)
    record = {
        "job_id": p["job_id"],
        "model": gs_url(p["model_dir"]),
        "gate": gs_url(f"{p['model_dir']}/gate.json"),
        "current": gs_url(CURRENT_POINTER),
    }
    (folder / "training_run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def training_tasks(tag: str, stamp: str, only: str | None = None) -> None:
    """Add the training pipeline's steps to the pipeline being defined; with `only`, just that step."""
    s, p = steps(tag), training_paths(stamp)
    tasks = {
        "Ingestion": lambda: configure(
            s.ingestion(data_dir=f"{BENCH_INPUT}/data", mapping=BENCH_MAPPING, output_dir=p["normalized"]),
            "Ingestion",
            tag,
            cpu="2",
            memory="8G",
        ),
        "Matching": lambda: with_wandb(
            configure(
                s.matching(normalized_dir=p["normalized"], out_dir=p["matching"]),
                "Matching",
                tag,
                cpu=MATCHING_CPU,
                memory=MATCHING_MEMORY,
            )
        ),
        "Fusion": lambda: configure(
            s.fusion_tuned(
                normalized_dir=p["normalized"],
                matching_dir=p["matching"],
                out_root=p["runs"],
                run_id=p["run_id"],
            ),
            "Fusion",
            tag,
        ),
        "Features": lambda: configure(s.features(run_dir=p["run_dir"]), "Features", tag),
        "Training": lambda: (
            model_training(
                project=GCP_PROJECT,
                location=GCP_REGION,
                staging_bucket=PIPELINE_ROOT,
                image=image("fusion", tag),
                run_dir=p["run_dir"],
                model_dir=p["model_dir"],
                service_account=GCS_SERVICE_ACCOUNT,
                wandb_entity=WANDB_ENTITY,
                wandb_project=WANDB_PROJECT,
                wandb_secret=WANDB_SECRET,
                bench=BENCH,
                machine_type=TRAIN_MACHINE,
                timeout_seconds=int(TIME_LIMIT),
            )
            .set_display_name("Training")
            .set_caching_options(False)
        ),
        "Gate": lambda: configure(s.gate(candidate_dir=p["model_dir"]), "Gate", tag, cpu="2", memory="8G"),
        "Promote": lambda: (
            promote_model(model_dir=p["model_dir"], models_root=MODELS, commit=tag)
            .set_display_name("Promote")
            .set_caching_options(False)
        ),
    }
    previous = None
    for name, make in tasks.items():
        if only and name != only:
            continue
        task = make()
        if previous is not None:
            task.after(previous)
        previous = task


def training_pipeline(tag: str, stamp: str):
    """Ingestion -> Matching -> Fusion (tuned, validation) -> Features -> Training (custom job, W&B) -> Gate
    (fusion-gate against the current model) -> Promote (only after the gate accepts the model)."""

    @dsl.pipeline(name="trustmerge-training-pipeline")
    def pipeline():
        training_tasks(tag, stamp)

    return pipeline


def training_step_pipeline(tag: str, stamp: str, step: str):
    """One step of the training pipeline as a pipeline of its own, on the work folder train-<stamp>."""

    @dsl.pipeline(name=f"trustmerge-training-{step.lower()}")
    def pipeline():
        training_tasks(tag, stamp, only=step)

    return pipeline


SOURCE_NAME = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


def source_name(raw: str) -> str:
    """A new source's name, lowercased: letters, digits and single underscores, at most 40 characters, and not
    schema_mapping. It becomes a file name, part of every pair's name (a__b) and a Vertex AI label value."""
    name = raw.strip().lower()
    if not SOURCE_NAME.match(name) or len(name) > 40 or name == "schema_mapping":
        raise ValueError(
            f"source name {raw!r}: use letters, digits and single underscores (at most 40), "
            "not schema_mapping"
        )
    return name


def new_run_id(now: datetime, suffix: str) -> str:
    """An upload run's ID: the Vertex AI job ID, the work folder and the run folder (the API uses the same form)."""
    return f"upload-{now:%Y%m%d-%H%M%S}-{suffix}"


def upload_pipeline(tag: str):
    """Ingestion -> Matching -> Fusion (calibrated) on the three benchmark sources plus the uploaded one."""
    s = steps(tag)

    @dsl.pipeline(name="trustmerge-upload-pipeline")
    def pipeline(run_id: str, source_name: str, started_from: str = "terminal"):
        work = f"{WORK}/{run_id}"
        ingestion = configure(
            s.ingestion(
                data_dir=f"{work}/input/data",
                mapping=f"{work}/input/schema_mapping.csv",
                output_dir=f"{work}/normalized",
            ),
            "Ingestion",
            tag,
            cpu="2",
            memory="8G",
        )
        matching = with_wandb(
            configure(
                s.matching(normalized_dir=f"{work}/normalized", out_dir=f"{work}/matching"),
                "Matching",
                tag,
                cpu=MATCHING_CPU,
                memory=MATCHING_MEMORY,
            )
        ).after(ingestion)
        configure(
            s.fusion_calibrated(
                normalized_dir=f"{work}/normalized",
                matching_dir=f"{work}/matching",
                run_id=run_id,
                source_name=source_name,
                started_from=started_from,
            ),
            "Fusion",
            tag,
        ).after(matching)

    return pipeline


def compose_mapping(bench_csv: str, source: str, extra_csv: str | None) -> str:
    """The benchmark sources' saved mapping without the rows of `source`, plus the rows of `extra_csv` (the
    uploaded source's confirmed mapping). Without extra rows the source has none, so ingestion asks Gemini."""
    bench = list(csv.DictReader(io.StringIO(bench_csv)))
    fields = (
        list(bench[0]) if bench else ["source_dataset", "source_column", "target_dataset", "target_column"]
    )
    out = [row for row in bench if row["source_dataset"] != source]
    if extra_csv:
        extra = list(csv.DictReader(io.StringIO(extra_csv)))
        fields += [f for f in (extra[0] if extra else {}) if f not in fields]
        out += extra
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields, restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(out)
    return buffer.getvalue()


def prepare_work_folder(client, run_id: str, csv_path: Path, source: str, mapping_path: Path | None) -> None:
    """Write an upload run's input: the new source, its mapping, and the benchmark sources it does not replace."""
    bucket = client.bucket(GCS_BUCKET_NAME)
    work = f"pipeline/{run_id}/input"
    bucket.blob(f"{work}/data/{source}.csv").upload_from_filename(str(csv_path))
    bench_mapping = bucket.blob("bench/schema_mapping.csv").download_as_text()
    extra = Path(mapping_path).read_text() if mapping_path else None
    bucket.blob(f"{work}/schema_mapping.csv").upload_from_string(
        compose_mapping(bench_mapping, source, extra), content_type="text/csv"
    )
    for other in BENCHMARK_SOURCES:
        if other == source:
            continue  # an upload named like a benchmark source replaces it in this run
        for name in (f"{other}.csv", f"{other}_metadata.json"):
            bucket.copy_blob(bucket.blob(f"{BENCH_DATA_PREFIX}/{name}"), bucket, f"{work}/data/{name}")


def resolved_steps(spec: dict, values: dict[str, str]) -> list[tuple[str, str, list[str]]]:
    """A compiled pipeline's container steps in run order: (display name, image, arguments with every
    placeholder replaced by the pipeline parameters in `values`)."""
    tasks = spec["root"]["dag"]["tasks"]
    order, done = [], set()
    while len(order) < len(tasks):
        ready = sorted(
            k for k, t in tasks.items() if k not in done and set(t.get("dependentTasks", [])) <= done
        )
        if not ready:
            raise ValueError("the pipeline's steps depend on each other in a cycle")
        order += ready
        done |= set(ready)

    def fill(text: str) -> str:
        for name, value in values.items():
            text = text.replace("{{$.inputs.parameters['pipelinechannel--%s']}}" % name, str(value))  # noqa: UP031 (KFP's {{ }})
        return text

    out = []
    for key in order:
        task = tasks[key]
        executor = spec["components"][task["componentRef"]["name"]]["executorLabel"]
        container = spec["deploymentSpec"]["executors"][executor]["container"]
        inputs = {}
        for name, param in task.get("inputs", {}).get("parameters", {}).items():
            if "componentInputParameter" in param:
                inputs[name] = str(values[param["componentInputParameter"]])
            else:
                inputs[name] = fill(str(param["runtimeValue"]["constant"]))
        args = []
        for arg in container.get("args", []):
            for name, value in inputs.items():
                arg = arg.replace("{{$.inputs.parameters['%s']}}" % name, value)  # noqa: UP031 (KFP's {{ }})
            args.append(arg)
        out.append((task["taskInfo"]["name"], container["image"], args))
    return out


def local_commands(spec: dict, values: dict[str, str]) -> list[str]:
    """`docker run` commands that rerun a compiled pipeline's steps on this machine, with $LOCAL_GCS standing in
    for the Cloud Storage mount (its trustmerge-data and trustmerge-models folders)."""
    mounts = (
        '-v "$LOCAL_GCS/trustmerge-data:/gcs/trustmerge-data" '
        '-v "$LOCAL_GCS/trustmerge-models:/gcs/trustmerge-models:ro"'
    )
    return [
        f"docker run --rm --platform linux/amd64 {mounts} {shlex.join([image, *args])}"
        for _, image, args in resolved_steps(spec, values)
    ]


def smoke_pipeline(image: str):
    """One step on an existing image: proves the image pull, the permissions and the /gcs/ mount."""

    @dsl.container_component
    def mount_check():
        return dsl.ContainerSpec(image=image, command=[], args=["bash", "-c", SMOKE])

    @dsl.pipeline(name="trustmerge-smoke")
    def pipeline():
        mount_check().set_display_name("Mount check").set_caching_options(False)

    return pipeline


STEP_FLAGS = {
    "ingestion": "Ingestion",
    "matching": "Matching",
    "fusion": "Fusion",
    "features": "Features",
    "training": "Training",
    "gate": "Gate",
    "promote": "Promote",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description="TrustMerge workflow CLI")
    parser.add_argument(
        "--training_pipeline",
        action="store_true",
        help="Training pipeline: ingestion, matching, fusion, features, training (W&B), gate, promote",
    )
    for flag, name in STEP_FLAGS.items():
        parser.add_argument(f"--{flag}", action="store_true", help=f"Run just the {name} step")
    parser.add_argument(
        "--work_id", help="Work folder of the one-step flags, train-<stamp> (default: a new one)"
    )
    parser.add_argument(
        "--upload_pipeline",
        action="store_true",
        help="Upload pipeline: add a source (--csv, --source, optional --mapping) and make a run",
    )
    parser.add_argument("--csv", type=Path, help="The new source's CSV, for --upload_pipeline")
    parser.add_argument("--source", help="The new source's name, for --upload_pipeline")
    parser.add_argument(
        "--mapping",
        type=Path,
        help="The new source's schema mapping (ingestion's format); without it Gemini maps it",
    )
    parser.add_argument(
        "--local_commands",
        action="store_true",
        help="Print docker commands that rerun a compiled upload pipeline (--template) locally",
    )
    parser.add_argument("--template", type=Path, help="Compiled pipeline YAML, for --local_commands")
    parser.add_argument("--run_id", help="Run ID, for --local_commands")
    parser.add_argument("--source_name", help="Source name, for --local_commands")
    parser.add_argument(
        "--started_from",
        choices=["app", "terminal"],
        default="terminal",
        help="Where the run was started, for --local_commands",
    )
    parser.add_argument("--smoke", action="store_true", help="One-step pipeline that checks the /gcs/ mount")
    parser.add_argument("--image", help="Image for --smoke, e.g. the deployed API image")
    parser.add_argument("--tag", default=IMAGE_TAG, help="Tag of the team's images (default $IMAGE_TAG)")
    parser.add_argument("--compile_only", action="store_true", help="Write the YAML, submit nothing")
    args = parser.parse_args(argv)
    steps_asked = [flag for flag in STEP_FLAGS if getattr(args, flag)]

    if (args.training_pipeline or steps_asked or args.upload_pipeline) and not args.tag:
        parser.error(
            "set --tag or IMAGE_TAG to the tag of the team's images (scripts/deploy.sh pipelines prints it)"
        )

    if args.training_pipeline:
        stamp = new_stamp()
        path = compile_pipeline(training_pipeline(args.tag, stamp), "training_pipeline")
        print(f"compiled {path}; work folder {training_paths(stamp)['work']}")
        # Where this run's model and gate decision will be, for scripts and the retrain workflow's summary
        record = write_run_record(path.parent, stamp)
        print(f"model folder {record['model']}; gate decision {record['gate']}")
        if not args.compile_only:
            submit(
                path,
                f"trustmerge-training-pipeline-{stamp}",
                job_id=training_paths(stamp)["job_id"],
                labels={"tm_pipeline": "training"},
            )
    elif steps_asked:
        if args.work_id:
            if not args.work_id.startswith("train-"):
                parser.error("--work_id is train-<stamp>, the training run's work folder")
            stamp = args.work_id.removeprefix("train-")
        elif steps_asked == ["ingestion"]:
            stamp = new_stamp()
        else:
            parser.error("--work_id train-<stamp> names the work folder the earlier steps wrote")
        for flag in steps_asked:
            name = STEP_FLAGS[flag]
            path = compile_pipeline(training_step_pipeline(args.tag, stamp, name), f"training_{flag}")
            print(f"compiled {path}; work folder {training_paths(stamp)['work']}")
            if not args.compile_only:
                submit(
                    path, f"trustmerge-{flag}-{stamp}-{generate_uuid(4)}", labels={"tm_pipeline": "training"}
                )
    elif args.upload_pipeline:
        path = compile_pipeline(upload_pipeline(args.tag), "upload_pipeline")
        print(f"compiled {path}")
        if not args.compile_only:
            if not (args.csv and args.source):
                parser.error("--upload_pipeline needs --csv and --source (or --compile_only)")
            try:
                args.source = source_name(args.source)
            except ValueError as e:
                parser.error(str(e))
            from google.cloud import storage

            run_id = new_run_id(datetime.now(UTC), secrets.token_hex(2))
            prepare_work_folder(
                storage.Client(project=GCP_PROJECT), run_id, args.csv, args.source, args.mapping
            )
            print(
                f"run {run_id}, source {args.source}: input in gs://{GCS_BUCKET_NAME}/pipeline/{run_id}/input/"
            )
            submit(
                path,
                f"trustmerge-upload-pipeline-{run_id}",
                job_id=run_id,
                parameter_values={"run_id": run_id, "source_name": args.source, "started_from": "terminal"},
                labels={"tm_pipeline": "upload", "tm_source": args.source, "tm_started_from": "terminal"},
            )
            print(f"run {run_id} finished: gs://{GCS_BUCKET_NAME}/runs/{run_id}/")
    elif args.local_commands:
        if not (args.template and args.run_id and args.source_name):
            parser.error("--local_commands needs --template, --run_id and --source_name")
        spec = yaml.safe_load(args.template.read_text())
        values = {"run_id": args.run_id, "source_name": args.source_name, "started_from": args.started_from}
        print("\n".join(local_commands(spec, values)))
    elif args.smoke:
        if not args.image:
            parser.error("--smoke needs --image")
        path = compile_pipeline(smoke_pipeline(args.image), "smoke")
        print(f"compiled {path}")
        if not args.compile_only:
            submit(path, f"trustmerge-smoke-{generate_uuid()}")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
