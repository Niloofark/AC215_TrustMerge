"""The workflow CLI: pipelines compile to the shape Agent Platform runs, and runs are submitted as tm-train."""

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
