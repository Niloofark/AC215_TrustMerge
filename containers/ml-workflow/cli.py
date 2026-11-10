"""TrustMerge ML workflow: Kubeflow pipelines that run the team's containers on Agent Platform (Vertex AI).

Laid out like the course's ml-workflow (dlops-io/ml-workflow, src/workflow): this file holds the container
components, the pipelines and one flag per pipeline; each flag compiles its pipeline to compiled/<name>.yaml and
submits it to Agent Platform Pipelines, running as tm-train.

    python cli.py --smoke --image <image>      one step that lists runs/ and writes a file through the /gcs/ mount
    python cli.py --smoke --image <image> --compile_only    write the YAML, submit nothing
"""

import argparse
import os
import random
import string
from pathlib import Path

import google.cloud.aiplatform as aip
from kfp import compiler, dsl

GCP_PROJECT = os.environ.get("GCP_PROJECT", "trustmerge")
GCP_REGION = os.environ.get("GCP_REGION", "us-central1")
GCS_BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", "trustmerge-data")
GCS_SERVICE_ACCOUNT = os.environ.get("GCS_SERVICE_ACCOUNT", "tm-train@trustmerge.iam.gserviceaccount.com")
PIPELINE_ROOT = "gs://trustmerge-data/pipeline_root"
REGISTRY = "us-central1-docker.pkg.dev/trustmerge/trustmerge"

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


def smoke_pipeline(image: str):
    """One step on an existing image: proves the image pull, the permissions and the /gcs/ mount."""

    @dsl.container_component
    def mount_check():
        return dsl.ContainerSpec(image=image, command=[], args=["bash", "-c", SMOKE])

    @dsl.pipeline(name="trustmerge-smoke")
    def pipeline():
        mount_check().set_display_name("Mount check").set_caching_options(False)

    return pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(description="TrustMerge workflow CLI")
    parser.add_argument("--smoke", action="store_true", help="One-step pipeline that checks the /gcs/ mount")
    parser.add_argument("--image", help="Image for --smoke, e.g. the deployed API image")
    parser.add_argument("--compile_only", action="store_true", help="Write the YAML, submit nothing")
    args = parser.parse_args(argv)

    if args.smoke:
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
