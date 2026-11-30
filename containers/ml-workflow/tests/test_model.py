"""The training component starts a Vertex AI custom training job on the fusion image, without the W&B key."""

import sys
import types

import google.cloud

import model

TAG = "abc123def456"
REG = "us-central1-docker.pkg.dev/trustmerge/trustmerge"


class FakeJob:
    """Stands in for aiplatform.CustomContainerTrainingJob and records what it was given."""

    def __init__(self, recorded):
        self.recorded = recorded

    def __call__(self, **kwargs):
        self.recorded["job"] = kwargs
        return self

    def run(self, **kwargs):
        self.recorded["run"] = kwargs


def test_training_starts_a_container_job_on_the_fusion_image_without_the_key(monkeypatch):
    recorded = {}
    fake = types.SimpleNamespace(
        init=lambda **k: recorded.setdefault("init", k), CustomContainerTrainingJob=FakeJob(recorded)
    )
    monkeypatch.setitem(sys.modules, "google.cloud.aiplatform", fake)
    monkeypatch.setattr(google.cloud, "aiplatform", fake, raising=False)
    model.model_training.python_func(
        project="trustmerge",
        location="us-central1",
        staging_bucket="gs://trustmerge-data/pipeline_root",
        image=f"{REG}/fusion:{TAG}",
        run_dir="/gcs/trustmerge-data/pipeline/train-20261111-1530/runs/20261111-1530_tuned_validation_pipeline",
        model_dir="/gcs/trustmerge-models/20261111-1530_tuned_validation_pipeline__logreg",
        service_account="tm-train@trustmerge.iam.gserviceaccount.com",
        wandb_entity="niloofar_karimi-harvard-university",
        wandb_project="trustmerge",
        wandb_secret="projects/trustmerge/secrets/wandb-api-key/versions/latest",
        bench="/gcs/trustmerge-data/bench/madi",
    )
    job, run = recorded["job"], recorded["run"]
    assert job["container_uri"] == f"{REG}/fusion:{TAG}"
    assert job["command"][0] == "fusion-train" and "--wandb" in job["command"]
    assert (
        job["command"][job["command"].index("--out") + 1]
        == "/gcs/trustmerge-models/20261111-1530_tuned_validation_pipeline__logreg"
    )
    # fusion-train copies the benchmark's value checks into the model folder, so fusion-serve can serve it
    assert job["command"][job["command"].index("--bench") + 1] == "/gcs/trustmerge-data/bench/madi"
    assert run["service_account"] == "tm-train@trustmerge.iam.gserviceaccount.com"
    assert run["sync"] is True and run["timeout"] == 3600
    assert run["environment_variables"]["WANDB_API_KEY_SECRET"].endswith("wandb-api-key/versions/latest")
    assert "WANDB_API_KEY" not in run["environment_variables"]
    assert not any("WANDB_API_KEY=" in a for a in job["command"] + list(run.get("args") or []))
