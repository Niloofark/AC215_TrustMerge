"""The training step: a Python component that starts a Vertex AI custom training job and waits for it.

As in the course's ml-workflow (src/workflow/model.py), training runs as its own serverless job, which shows under
Agent Platform > Training, not inside the pipeline step. The course packages its trainer for a prebuilt TensorFlow
image; here the job runs the fusion image itself (fusion-train), so the cloud runs the same code as the container.
The W&B key is not passed: the job gets the secret's name and fusion reads the key when it starts. --bench points
fusion-train at the benchmark in the bucket, so it copies the value checks (schema/) into the model folder and
fusion-serve can serve that folder on its own.
"""

from kfp import dsl


# The SDK version locked in uv.lock (a test keeps them in step), so every run installs the same one
@dsl.component(base_image="python:3.12-slim", packages_to_install=["google-cloud-aiplatform==2.7.0"])
def model_training(
    project: str,
    location: str,
    staging_bucket: str,
    image: str,
    run_dir: str,
    model_dir: str,
    service_account: str,
    wandb_entity: str,
    wandb_project: str,
    wandb_secret: str,
    bench: str,
    machine_type: str = "n1-standard-4",
    timeout_seconds: int = 3600,
):
    import google.cloud.aiplatform as aip

    aip.init(project=project, location=location, staging_bucket=staging_bucket)
    job = aip.CustomContainerTrainingJob(
        display_name=f"trustmerge-fusion-train-{model_dir.rsplit('/', 1)[-1]}",
        container_uri=image,
        command=["fusion-train", "--run", run_dir, "--out", model_dir, "--bench", bench, "--wandb"],
    )
    print(f"Training on {image}: {run_dir} -> {model_dir}")
    job.run(
        replica_count=1,
        machine_type=machine_type,
        service_account=service_account,
        environment_variables={
            "WANDB_ENTITY": wandb_entity,
            "WANDB_PROJECT": wandb_project,
            "WANDB_API_KEY_SECRET": wandb_secret,
        },
        timeout=timeout_seconds,
        sync=True,
    )
