"""The workflow CLI: pipelines compile to the shape Agent Platform runs, and runs are submitted as tm-train."""

import re

import yaml

import cli

API_IMAGE = "us-central1-docker.pkg.dev/trustmerge/trustmerge/api:abc123def456"


def test_smoke_pipeline_runs_one_step_on_the_given_image(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spec = yaml.safe_load(cli.compile_pipeline(cli.smoke_pipeline(API_IMAGE), "smoke").read_text())
    (executor,) = spec["deploymentSpec"]["executors"].values()
    container = executor["container"]
    assert container["image"] == API_IMAGE
    assert not container.get("command")  # command=[]: the image's entrypoint runs
    assert container["args"][:2] == ["bash", "-c"]
    assert "/gcs/trustmerge-data/pipeline/smoke/" in container["args"][2]


def test_submit_turns_caching_off_and_runs_as_tm_train(tmp_path, monkeypatch):
    calls = {}

    class FakeJob:
        def __init__(self, **kwargs):
            calls["job"] = kwargs

        def run(self, **kwargs):
            calls["run"] = kwargs

    monkeypatch.setattr(cli.aip, "init", lambda **kwargs: None)
    monkeypatch.setattr(cli.aip, "PipelineJob", FakeJob)
    cli.submit(tmp_path / "x.yaml", "trustmerge-smoke")
    assert calls["job"]["enable_caching"] is False
    assert calls["job"]["pipeline_root"] == "gs://trustmerge-data/pipeline_root"
    assert calls["run"] == {"service_account": "tm-train@trustmerge.iam.gserviceaccount.com"}


TAG = "abc123def456"
REG = "us-central1-docker.pkg.dev/trustmerge/trustmerge"
STAMP = "20261111-1530"
BENCH_INPUT = "/gcs/trustmerge-data/bench/madi/use cases/companies/base/input"


def compiled(tmp_path, monkeypatch, func, name) -> dict:
    monkeypatch.chdir(tmp_path)
    return yaml.safe_load(cli.compile_pipeline(func, name).read_text())


def container_executors(spec):
    """The container steps' executors (not the Python component's)."""
    return [e["container"] for e in spec["deploymentSpec"]["executors"].values()
            if e["container"]["image"].startswith(REG)]


def step_args(spec, display_name):
    """A step's arguments with its input placeholders replaced by the values the pipeline passes."""
    (task,) = [t for t in spec["root"]["dag"]["tasks"].values() if t["taskInfo"]["name"] == display_name]
    executor = spec["components"][task["componentRef"]["name"]]["executorLabel"]
    args = spec["deploymentSpec"]["executors"][executor]["container"]["args"]
    values = {name: p.get("runtimeValue", {}).get("constant", p)
              for name, p in task.get("inputs", {}).get("parameters", {}).items()}
    out = []
    for arg in args:
        for name, value in values.items():
            arg = arg.replace("{{$.inputs.parameters['%s']}}" % name, str(value))
        out.append(arg)
    return out


def test_training_pipeline_runs_its_steps_in_order(tmp_path, monkeypatch):
    tasks = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")["root"]["dag"]["tasks"]
    key = {t["taskInfo"]["name"]: k for k, t in tasks.items()}
    assert set(key) == {"Ingestion", "Matching", "Fusion", "Features", "Training"}
    for before, after in [("Ingestion", "Matching"), ("Matching", "Fusion"), ("Fusion", "Features"),
                          ("Features", "Training")]:
        assert tasks[key[after]]["dependentTasks"] == [key[before]]


def test_every_step_has_caching_off(tmp_path, monkeypatch):
    tasks = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")["root"]["dag"]["tasks"]
    assert not any(t.get("cachingOptions", {}).get("enableCache") for t in tasks.values())


def test_step_images_are_named_by_the_commit_tag(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    images = {e["container"]["image"] for e in spec["deploymentSpec"]["executors"].values()}
    assert images == {f"{REG}/ingestion:{TAG}", f"{REG}/matching:{TAG}", f"{REG}/fusion:{TAG}", "python:3.12-slim"}


def test_steps_keep_the_entrypoint_and_pass_each_argument_alone(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    containers = container_executors(spec)
    assert len(containers) == 4
    for container in containers:
        assert not container.get("command")  # command=[]: the image's entrypoint runs the arguments
        assert container["args"][:2] == ["timeout", "3600"]
    args = step_args(spec, "Ingestion")
    assert args[args.index("--input-dir") + 1] == BENCH_INPUT
    assert args[args.index("--output-dir") + 1] == f"/gcs/trustmerge-data/pipeline/train-{STAMP}/normalized"


def test_fusion_writes_its_run_in_the_work_folder_and_the_model_goes_to_the_models_bucket(tmp_path, monkeypatch):
    paths = cli.training_paths(STAMP)
    assert paths["job_id"] == f"train-{STAMP}"
    assert paths["run_id"] == f"{STAMP}_tuned_validation_pipeline"
    assert paths["run_dir"] == f"/gcs/trustmerge-data/pipeline/train-{STAMP}/runs/{STAMP}_tuned_validation_pipeline"
    assert paths["model_dir"] == f"/gcs/trustmerge-models/{STAMP}_tuned_validation_pipeline__logreg"
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    args = step_args(spec, "Fusion")
    assert [args[args.index(flag) + 1] for flag in ("--method", "--split", "--clusters", "--run-id")] == [
        "tuned", "validation", "pipeline", paths["run_id"]]


def test_nothing_in_the_pipeline_carries_the_wandb_key(tmp_path, monkeypatch):
    compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    text = (tmp_path / "compiled/t.yaml").read_text()
    assert re.findall(r"WANDB_API_KEY(?!_SECRET)", text) == []
    assert "wandb-api-key/versions/latest" in text  # the secret's name, not its value
