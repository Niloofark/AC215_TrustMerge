"""TrustMerge ML workflow: Kubeflow pipelines that run the team's containers on Agent Platform (Vertex AI).

Laid out like the course's ml-workflow (dlops-io/ml-workflow, src/workflow): this file holds the container
components, the pipelines and one flag per pipeline; each flag compiles its pipeline to compiled/<name>.yaml and
submits it to Agent Platform Pipelines, running as tm-train.

    python cli.py --training_pipeline          ingestion, matching, fusion (tuned), features, then a Vertex AI
                                               custom training job on the fusion image, logged in W&B
    python cli.py --ingestion | --matching | --fusion | --features | --training [--work_id train-<stamp>]
                                               one step of the training pipeline as a pipeline of its own
    python cli.py --smoke --image <image>      one step that lists runs/ and writes a file through the /gcs/ mount
Every flag takes --compile_only (write the YAML, submit nothing) and --tag (the images' tag, default $IMAGE_TAG).

The steps share files through the Cloud Storage mount Agent Platform gives containers (/gcs/<bucket>/), not KFP
artifacts, so their order is set with .after() and caching is off (a cached step would write nothing).
"""

import argparse
import os
import random
import string
import types
from datetime import UTC, datetime
from pathlib import Path

import google.cloud.aiplatform as aip
from kfp import compiler, dsl

from model import model_training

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
# Per-run work folders, and the model folders the training job writes
WORK = "/gcs/trustmerge-data/pipeline"
MODELS = "/gcs/trustmerge-models"
# Every container step runs under `timeout`: KFP on Agent Platform has no time limit per task
TIME_LIMIT = "3600"
# W&B: the job gets the secret's name, never the key (fusion reads it when the run starts)
WANDB_SECRET = "projects/trustmerge/secrets/wandb-api-key/versions/latest"
WANDB_ENTITY = "niloofar_karimi-harvard-university"
WANDB_PROJECT = "trustmerge"
TRAIN_MACHINE = "n1-standard-4"  # CPU: the model is a logistic regression

# The smoke step: Agent Platform mounts Cloud Storage at /gcs/<bucket>/, which the pipelines use to share files
SMOKE = (
    "set -e; ls /gcs/trustmerge-data/runs; "
    "mkdir -p /gcs/trustmerge-data/pipeline/smoke; "
    'date -u +%Y-%m-%dT%H:%M:%SZ | tee "/gcs/trustmerge-data/pipeline/smoke/$(hostname).txt"'
)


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
    parameter_values: dict | None = None,
    labels: dict | None = None,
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
            image=image("ingestion", tag), command=[],
            args=["timeout", TIME_LIMIT, "python", "cli.py", "--input-dir", BENCH_INPUT, "--data-dir", data_dir,
                  "--mapping", mapping, "--output-dir", output_dir])

    @dsl.container_component
    def matching(normalized_dir: str, out_dir: str):
        return dsl.ContainerSpec(
            image=image("matching", tag), command=[],
            args=["timeout", TIME_LIMIT, "python", "cli.py", "--normalized-dir", normalized_dir, "--schema", SCHEMA,
                  "--out-dir", out_dir])

    @dsl.container_component
    def fusion_tuned(normalized_dir: str, matching_dir: str, out_root: str, run_id: str):
        return dsl.ContainerSpec(
            image=image("fusion", tag), command=[],
            args=["timeout", TIME_LIMIT, "fusion-run", "--method", "tuned", "--split", "validation",
                  "--clusters", "pipeline", "--bench", BENCH, "--normalized-dir", normalized_dir,
                  "--membership", f"{matching_dir}/membership.csv", "--pairs", f"{matching_dir}/pairs.csv",
                  "--out-root", out_root, "--run-id", run_id])

    @dsl.container_component
    def features(run_dir: str):
        return dsl.ContainerSpec(
            image=image("fusion", tag), command=[],
            args=["timeout", TIME_LIMIT, "fusion-features", "--run", run_dir, "--bench", BENCH])

    return types.SimpleNamespace(ingestion=ingestion, matching=matching, fusion_tuned=fusion_tuned,
                                 features=features)


def configure(task, name: str, tag: str, cpu: str = "4", memory: str = "16G"):
    """Name a step, size it, record the commit, and turn caching off."""
    return (task.set_display_name(name).set_cpu_limit(cpu).set_memory_limit(memory)
            .set_env_variable("GIT_SHA", tag).set_caching_options(False))


def new_stamp(now: datetime | None = None) -> str:
    return f"{(now or datetime.now(UTC)):%Y%m%d-%H%M}"


def training_paths(stamp: str) -> dict[str, str]:
    """The training run's work folder, fusion run and model folder (stamp: %Y%m%d-%H%M, UTC)."""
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


def training_tasks(tag: str, stamp: str, only: str | None = None) -> None:
    """Add the training pipeline's steps to the pipeline being defined; with `only`, just that step."""
    s, p = steps(tag), training_paths(stamp)
    tasks = {
        "Ingestion": lambda: configure(
            s.ingestion(data_dir=f"{BENCH_INPUT}/data", mapping=BENCH_MAPPING, output_dir=p["normalized"]),
            "Ingestion", tag, cpu="2", memory="8G"),
        "Matching": lambda: configure(
            s.matching(normalized_dir=p["normalized"], out_dir=p["matching"]), "Matching", tag),
        "Fusion": lambda: configure(
            s.fusion_tuned(normalized_dir=p["normalized"], matching_dir=p["matching"], out_root=p["runs"],
                           run_id=p["run_id"]), "Fusion", tag),
        "Features": lambda: configure(s.features(run_dir=p["run_dir"]), "Features", tag),
        "Training": lambda: model_training(
            project=GCP_PROJECT, location=GCP_REGION, staging_bucket=PIPELINE_ROOT, image=image("fusion", tag),
            run_dir=p["run_dir"], model_dir=p["model_dir"], service_account=GCS_SERVICE_ACCOUNT,
            wandb_entity=WANDB_ENTITY, wandb_project=WANDB_PROJECT, wandb_secret=WANDB_SECRET,
            machine_type=TRAIN_MACHINE, timeout_seconds=int(TIME_LIMIT),
        ).set_display_name("Training").set_caching_options(False),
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
    """Ingestion -> Matching -> Fusion (tuned, validation) -> Features -> Training (custom job, W&B)."""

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


def smoke_pipeline(image: str):
    """One step on an existing image: proves the image pull, the permissions and the /gcs/ mount."""

    @dsl.container_component
    def mount_check():
        return dsl.ContainerSpec(image=image, command=[], args=["bash", "-c", SMOKE])

    @dsl.pipeline(name="trustmerge-smoke")
    def pipeline():
        mount_check().set_display_name("Mount check").set_caching_options(False)

    return pipeline


STEP_FLAGS = {"ingestion": "Ingestion", "matching": "Matching", "fusion": "Fusion", "features": "Features",
              "training": "Training"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="TrustMerge workflow CLI")
    parser.add_argument("--training_pipeline", action="store_true",
                        help="Training pipeline: ingestion, matching, fusion, features, training (W&B)")
    for flag, name in STEP_FLAGS.items():
        parser.add_argument(f"--{flag}", action="store_true", help=f"Run just the {name} step")
    parser.add_argument("--work_id", help="Work folder of the one-step flags, train-<stamp> (default: a new one)")
    parser.add_argument("--smoke", action="store_true", help="One-step pipeline that checks the /gcs/ mount")
    parser.add_argument("--image", help="Image for --smoke, e.g. the deployed API image")
    parser.add_argument("--tag", default=IMAGE_TAG, help="Tag of the team's images (default $IMAGE_TAG)")
    parser.add_argument("--compile_only", action="store_true", help="Write the YAML, submit nothing")
    args = parser.parse_args(argv)
    steps_asked = [flag for flag in STEP_FLAGS if getattr(args, flag)]

    if (args.training_pipeline or steps_asked) and not args.tag:
        parser.error("set --tag or IMAGE_TAG to the tag of the team's images (scripts/deploy.sh pipelines prints it)")

    if args.training_pipeline:
        stamp = new_stamp()
        path = compile_pipeline(training_pipeline(args.tag, stamp), "training_pipeline")
        print(f"compiled {path}; work folder {training_paths(stamp)['work']}")
        if not args.compile_only:
            submit(path, f"trustmerge-training-pipeline-{stamp}", job_id=training_paths(stamp)["job_id"],
                   labels={"tm_pipeline": "training"})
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
                submit(path, f"trustmerge-{flag}-{stamp}-{generate_uuid(4)}", labels={"tm_pipeline": "training"})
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
