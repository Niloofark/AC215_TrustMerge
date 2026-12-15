"""The workflow CLI: pipelines compile to the shape Agent Platform runs, and runs are submitted as tm-train."""

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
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
    assert (
        "ls /gcs/trustmerge-models" in container["args"][2]
    )  # the training job writes there; fusion reads it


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
    return [
        e["container"]
        for e in spec["deploymentSpec"]["executors"].values()
        if e["container"]["image"].startswith(REG)
    ]


def step_args(spec, display_name):
    """A step's arguments with its input placeholders replaced by the values the pipeline passes."""
    (task,) = [t for t in spec["root"]["dag"]["tasks"].values() if t["taskInfo"]["name"] == display_name]
    executor = spec["components"][task["componentRef"]["name"]]["executorLabel"]
    args = spec["deploymentSpec"]["executors"][executor]["container"]["args"]
    values = {
        name: p.get("runtimeValue", {}).get("constant", p)
        for name, p in task.get("inputs", {}).get("parameters", {}).items()
    }
    out = []
    for arg in args:
        for name, value in values.items():
            arg = arg.replace("{{$.inputs.parameters['%s']}}" % name, str(value))  # noqa: UP031 (KFP's {{ }})
        out.append(arg)
    return out


def test_training_pipeline_runs_its_steps_in_order(tmp_path, monkeypatch):
    tasks = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")["root"]["dag"]["tasks"]
    key = {t["taskInfo"]["name"]: k for k, t in tasks.items()}
    assert set(key) == {"Ingestion", "Matching", "Fusion", "Features", "Training", "Gate", "Promote"}
    for before, after in [
        ("Ingestion", "Matching"),
        ("Matching", "Fusion"),
        ("Fusion", "Features"),
        ("Features", "Training"),
        ("Training", "Gate"),
        ("Gate", "Promote"),
    ]:
        assert tasks[key[after]]["dependentTasks"] == [key[before]]


def test_every_step_has_caching_off(tmp_path, monkeypatch):
    tasks = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")["root"]["dag"]["tasks"]
    assert not any(t.get("cachingOptions", {}).get("enableCache") for t in tasks.values())


def test_step_images_are_named_by_the_commit_tag(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    images = {e["container"]["image"] for e in spec["deploymentSpec"]["executors"].values()}
    assert images == {
        f"{REG}/ingestion:{TAG}",
        f"{REG}/matching:{TAG}",
        f"{REG}/fusion:{TAG}",
        "python:3.12-slim",
    }


def test_steps_keep_the_entrypoint_and_pass_each_argument_alone(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    containers = container_executors(spec)
    assert len(containers) == 5  # ingestion, matching, fusion, features, gate
    for container in containers:
        assert not container.get("command")  # command=[]: the image's entrypoint runs the arguments
        args = container["args"]
        # The fusion steps that read the current model start by resolving it (RESOLVE_CURRENT)
        start = 7 if args[:4] == RESOLVER else 0
        assert args[start : start + 2] == ["timeout", "3600"]
    args = step_args(spec, "Ingestion")
    assert args[args.index("--input-dir") + 1] == BENCH_INPUT
    assert args[args.index("--output-dir") + 1] == f"/gcs/trustmerge-data/pipeline/train-{STAMP}/normalized"


def test_fusion_writes_its_run_in_the_work_folder_and_the_model_goes_to_the_models_bucket(
    tmp_path, monkeypatch
):
    paths = cli.training_paths(STAMP)
    assert paths["job_id"] == f"train-{STAMP}"
    assert paths["run_id"] == f"{STAMP}_tuned_validation_pipeline"
    assert (
        paths["run_dir"]
        == f"/gcs/trustmerge-data/pipeline/train-{STAMP}/runs/{STAMP}_tuned_validation_pipeline"
    )
    assert paths["model_dir"] == f"/gcs/trustmerge-models/{STAMP}_tuned_validation_pipeline__logreg"
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    args = step_args(spec, "Fusion")
    assert [args[args.index(flag) + 1] for flag in ("--method", "--split", "--clusters", "--run-id")] == [
        "tuned",
        "validation",
        "pipeline",
        paths["run_id"],
    ]


def test_the_training_job_reads_the_benchmark_uploaded_to_the_bucket(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    (task,) = [t for t in spec["root"]["dag"]["tasks"].values() if t["taskInfo"]["name"] == "Training"]
    assert (
        task["inputs"]["parameters"]["bench"]["runtimeValue"]["constant"]
        == cli.BENCH
        == "/gcs/trustmerge-data/bench/madi"
    )


def test_nothing_in_the_pipeline_carries_the_wandb_key(tmp_path, monkeypatch):
    compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    text = (tmp_path / "compiled/t.yaml").read_text()
    assert re.findall(r"WANDB_API_KEY(?!_SECRET)", text) == []
    assert "wandb-api-key/versions/latest" in text  # the secret's name, not its value


REPO = Path(__file__).resolve().parents[4]


def rows(text):
    return list(csv.DictReader(io.StringIO(text)))


RID = "upload-20261111-153012-ab12"
MODEL = "@CURRENT_MODEL@"  # resolved through current.json when the step starts (RESOLVE_CURRENT)
RESOLVER = ["sh", "-c", cli.RESOLVE_CURRENT, "resolve-current"]


def test_upload_pipeline_runs_ingestion_matching_fusion_in_order(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.upload_pipeline(TAG), "u")
    tasks = spec["root"]["dag"]["tasks"]
    key = {t["taskInfo"]["name"]: k for k, t in tasks.items()}
    assert set(key) == {"Ingestion", "Matching", "Fusion"}
    assert tasks[key["Matching"]]["dependentTasks"] == [key["Ingestion"]]
    assert tasks[key["Fusion"]]["dependentTasks"] == [key["Matching"]]
    assert not any(t.get("cachingOptions", {}).get("enableCache") for t in tasks.values())
    images = {c["image"] for c in container_executors(spec)}
    assert images == {f"{REG}/ingestion:{TAG}", f"{REG}/matching:{TAG}", f"{REG}/fusion:{TAG}"}


def test_upload_pipeline_takes_only_the_run_id_source_and_origin(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.upload_pipeline(TAG), "u")
    assert set(spec["root"]["inputDefinitions"]["parameters"]) == {"run_id", "source_name", "started_from"}


def test_upload_fusion_uses_the_current_model_and_writes_to_the_runs_folder(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.upload_pipeline(TAG), "u")
    values = {"run_id": RID, "source_name": "acme", "started_from": "terminal"}
    commands = {name: args for name, _, args in cli.resolved_steps(spec, values)}
    args = commands["Fusion"]
    assert args[args.index("--model") + 1] == MODEL
    assert args[:7] == [
        *RESOLVER,
        "/gcs/trustmerge-models/current.json",
        "/gcs/trustmerge-models",
        cli.UPLOAD_MODEL,
    ]
    assert args[args.index("--out-root") + 1] == "/gcs/trustmerge-data/runs"
    assert args[args.index("--method") + 1] == "calibrated"
    assert [args[args.index(f) + 1] for f in ("--run-id", "--added-source", "--started-from")] == [
        RID,
        "acme",
        "terminal",
    ]
    ingestion = commands["Ingestion"]
    assert ingestion[ingestion.index("--data-dir") + 1] == f"/gcs/trustmerge-data/pipeline/{RID}/input/data"
    assert (
        ingestion[ingestion.index("--mapping") + 1]
        == f"/gcs/trustmerge-data/pipeline/{RID}/input/schema_mapping.csv"
    )


def test_matching_prints_its_checks_against_the_benchmark_labels_in_both_pipelines(tmp_path, monkeypatch):
    # Matching never learns from the labels; with them it logs how many true validation pairs each stage keeps
    for pipeline, values in [
        (cli.training_pipeline(TAG, STAMP), {}),
        (cli.upload_pipeline(TAG), {"run_id": RID, "source_name": "acme", "started_from": "terminal"}),
    ]:
        spec = compiled(tmp_path, monkeypatch, pipeline, "p")
        args = {name: a for name, _, a in cli.resolved_steps(spec, values)}["Matching"]
        assert args[args.index("--labels-dir") + 1] == f"{cli.BENCH_INPUT}/entitymatching"
        assert args[args.index("python") + 2] == "--normalized-dir"  # no stage named: all three run


def test_new_run_ids_fit_vertex_job_ids_and_run_folders():
    run_id = cli.new_run_id(datetime(2026, 11, 11, 15, 30, 12), "ab12")
    assert run_id == RID
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,127}", run_id)


def test_compose_mapping_replaces_an_existing_source():
    bench = (REPO / "data/normalized/schema_mapping.csv").read_text()
    extra = "source_dataset,source_column,target_dataset,target_column\nforbes,Company,target_schema,name\n"
    out = rows(cli.compose_mapping(bench, "forbes", extra))
    assert [r["source_column"] for r in out if r["source_dataset"] == "forbes"] == ["Company"]
    assert sum(r["source_dataset"] == "dbpedia" for r in out) == 9
    assert sum(r["source_dataset"] == "fullcontact" for r in out) == 6
    assert list(out[0]) == [
        "source_dataset",
        "source_column",
        "target_dataset",
        "target_column",
        "score",
        "notes",
    ]
    # A new source without a mapping: the benchmark rows only, so ingestion asks Gemini for it
    assert len(rows(cli.compose_mapping(bench, "acme", None))) == 21


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    def upload_from_filename(self, filename, **kwargs):
        self.bucket.uploads[self.name] = Path(filename).read_bytes()

    def upload_from_string(self, data, **kwargs):
        self.bucket.uploads[self.name] = data.encode() if isinstance(data, str) else data

    def download_as_text(self):
        return self.bucket.files[self.name]


class FakeBucket:
    def __init__(self, files):
        self.files, self.uploads, self.copies = files, {}, set()

    def blob(self, name):
        return FakeBlob(self, name)

    def copy_blob(self, blob, destination_bucket, new_name):
        self.copies.add(new_name)


def test_prepare_work_folder_leaves_out_the_replaced_benchmark_source(tmp_path):
    bucket = FakeBucket(
        {"bench/schema_mapping.csv": (REPO / "data/normalized/schema_mapping.csv").read_text()}
    )
    client = type("Client", (), {"bucket": lambda self, name: bucket})()
    csv = tmp_path / "forbes.csv"
    csv.write_text("ref,Company\nforbes:1,Acme\n")
    cli.prepare_work_folder(client, RID, csv, "forbes", None)
    assert bucket.copies == {
        f"pipeline/{RID}/input/data/{n}"
        for n in ["dbpedia.csv", "dbpedia_metadata.json", "fullcontact.csv", "fullcontact_metadata.json"]
    }
    assert set(bucket.uploads) == {
        f"pipeline/{RID}/input/data/forbes.csv",
        f"pipeline/{RID}/input/schema_mapping.csv",
    }
    mapping = rows(bucket.uploads[f"pipeline/{RID}/input/schema_mapping.csv"].decode())
    assert "forbes" not in {
        r["source_dataset"] for r in mapping
    }  # the replaced source's benchmark rows are gone


def test_local_commands_repeat_the_cloud_arguments(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.upload_pipeline(TAG), "u")
    values = {"run_id": RID, "source_name": "acme", "started_from": "terminal"}
    lines = cli.local_commands(spec, values)
    assert len(lines) == 3
    for line, (_name, image, args) in zip(lines, cli.resolved_steps(spec, values), strict=True):
        assert image in line and args[-1] in line
        assert '-v "$LOCAL_GCS/trustmerge-data:/gcs/trustmerge-data"' in line
        assert "{{" not in line
    assert "upload-20261111-153012-ab12" in lines[2] and "acme" in lines[2]
    assert lines[0].index("ingestion:") < len(lines[0]) and "fusion:" in lines[2]


def test_the_training_component_installs_the_locked_sdk(tmp_path, monkeypatch):
    lock = (Path(__file__).resolve().parents[2] / "uv.lock").read_text()
    locked = re.search(r'name = "google-cloud-aiplatform"\nversion = "([^"]+)"', lock).group(1)
    compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    text = (tmp_path / "compiled/t.yaml").read_text()
    assert f"google-cloud-aiplatform=={locked}" in text
    assert "google-cloud-aiplatform>=" not in text


def test_training_runs_started_in_the_same_minute_get_different_ids():
    assert cli.new_stamp(datetime(2026, 11, 11, 15, 30, 12)) == "20261111-153012"
    assert cli.new_stamp(datetime(2026, 11, 11, 15, 30, 12)) != cli.new_stamp(
        datetime(2026, 11, 11, 15, 30, 48)
    )


def test_source_names_are_checked_before_anything_is_uploaded():
    assert cli.source_name(" Acme_Corp ") == "acme_corp"
    assert cli.source_name("forbes") == "forbes"  # replaces the benchmark's Forbes in that run
    for bad in ("Acme Corp", "a__b", "_acme", "acme_", "schema_mapping", "acme.v2", "", "a" * 41):
        with pytest.raises(ValueError):
            cli.source_name(bad)


def test_started_from_is_app_or_terminal():
    with pytest.raises(SystemExit):
        cli.main(
            [
                "--local_commands",
                "--template",
                "t.yaml",
                "--run_id",
                RID,
                "--source_name",
                "acme",
                "--started_from",
                "somewhere",
            ]
        )


def test_matching_saves_its_models_in_the_models_bucket_and_logs_them_to_wandb(tmp_path, monkeypatch):
    # The same store in both pipelines, so an upload run loads the benchmark pairs' models the training run saved
    for pipeline, values in [
        (cli.training_pipeline(TAG, STAMP), {}),
        (cli.upload_pipeline(TAG), {"run_id": RID, "source_name": "acme", "started_from": "terminal"}),
    ]:
        spec = compiled(tmp_path, monkeypatch, pipeline, "p")
        args = {name: a for name, _, a in cli.resolved_steps(spec, values)}["Matching"]
        assert args[args.index("--model-store") + 1] == "/gcs/trustmerge-models/matching"
        assert "--wandb" in args
        (task,) = [t for t in spec["root"]["dag"]["tasks"].values() if t["taskInfo"]["name"] == "Matching"]
        executor = spec["components"][task["componentRef"]["name"]]["executorLabel"]
        env = {
            e["name"]: e["value"] for e in spec["deploymentSpec"]["executors"][executor]["container"]["env"]
        }
        assert env["WANDB_API_KEY_SECRET"] == cli.WANDB_SECRET
        assert {"WANDB_ENTITY", "WANDB_PROJECT"} <= set(env) and "WANDB_API_KEY" not in env


def test_matching_gets_16_cpus_and_32_gb_and_trains_its_pairs_at_once(tmp_path, monkeypatch):
    for pipeline, values in [
        (cli.training_pipeline(TAG, STAMP), {}),
        (cli.upload_pipeline(TAG), {"run_id": RID, "source_name": "acme", "started_from": "terminal"}),
    ]:
        spec = compiled(tmp_path, monkeypatch, pipeline, "p")
        args = {name: a for name, _, a in cli.resolved_steps(spec, values)}["Matching"]
        assert args[args.index("--workers") + 1] == "0"
        (task,) = [t for t in spec["root"]["dag"]["tasks"].values() if t["taskInfo"]["name"] == "Matching"]
        executor = spec["components"][task["componentRef"]["name"]]["executorLabel"]
        resources = spec["deploymentSpec"]["executors"][executor]["container"]["resources"]
        assert (resources["resourceCpuLimit"], resources["resourceMemoryLimit"]) == ("16", "32G")


def test_the_gate_compares_the_new_model_with_the_current_one(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    model_dir = cli.training_paths(STAMP)["model_dir"]
    args = step_args(spec, "Gate")
    assert args[:4] == RESOLVER
    assert args[7:10] == ["timeout", "3600", "fusion-gate"]
    assert args[args.index("--candidate") + 1] == model_dir
    assert args[args.index("--current") + 1] == MODEL
    assert args[args.index("--out") + 1] == f"{model_dir}/gate.json"
    (gate,) = [
        e["container"]
        for e in spec["deploymentSpec"]["executors"].values()
        if "fusion-gate" in e["container"].get("args", [])
    ]
    assert gate["image"] == f"{REG}/fusion:{TAG}"


def test_promote_runs_only_after_the_gate_and_gets_the_new_model(tmp_path, monkeypatch):
    spec = compiled(tmp_path, monkeypatch, cli.training_pipeline(TAG, STAMP), "t")
    tasks = spec["root"]["dag"]["tasks"]
    key = {t["taskInfo"]["name"]: k for k, t in tasks.items()}
    promote = tasks[key["Promote"]]
    # A failed Gate step (fusion-gate rejects the model) leaves Promote unrun: it depends on Gate alone
    assert promote["dependentTasks"] == [key["Gate"]]
    assert not promote.get("triggerPolicy")  # the default: run only if every dependency succeeded
    params = {k: v["runtimeValue"]["constant"] for k, v in promote["inputs"]["parameters"].items()}
    assert params == {
        "model_dir": cli.training_paths(STAMP)["model_dir"],
        "models_root": "/gcs/trustmerge-models",
        "commit": TAG,
    }


def test_gate_and_promote_run_alone_on_an_earlier_training_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.main(["--gate", "--promote", "--work_id", f"train-{STAMP}", "--tag", TAG, "--compile_only"])
    for flag, name in (("gate", "Gate"), ("promote", "Promote")):
        spec = yaml.safe_load((tmp_path / f"compiled/training_{flag}.yaml").read_text())
        assert [t["taskInfo"]["name"] for t in spec["root"]["dag"]["tasks"].values()] == [name]


def test_a_compiled_training_run_records_where_its_model_and_gate_decision_go(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "new_stamp", lambda: STAMP)
    cli.main(["--training_pipeline", "--tag", TAG, "--compile_only"])
    record = json.loads((tmp_path / "compiled/training_run.json").read_text())
    assert record == {
        "job_id": f"train-{STAMP}",
        "model": f"gs://trustmerge-models/{STAMP}_tuned_validation_pipeline__logreg",
        "gate": f"gs://trustmerge-models/{STAMP}_tuned_validation_pipeline__logreg/gate.json",
        "current": "gs://trustmerge-models/current.json",
    }


def test_gs_urls_only_come_from_the_mount():
    assert cli.gs_url("/gcs/trustmerge-models/current") == "gs://trustmerge-models/current"
    with pytest.raises(ValueError, match="not under the /gcs/ mount"):
        cli.gs_url("/data/models/current")


def resolve(root: Path, *command: str):
    """Run RESOLVE_CURRENT as a step would, with the models bucket at `root`; `command` is echoed back."""
    import subprocess

    return subprocess.run(
        [
            "sh",
            "-c",
            cli.RESOLVE_CURRENT,
            "resolve-current",
            str(root / "current.json"),
            str(root),
            "pinned",
            "printf",
            "%s|",
            *command,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def model(root: Path, name: str) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "model.json").write_text("{}")


def test_the_current_model_is_the_folder_current_json_names(tmp_path):
    model(tmp_path, "pinned")
    model(tmp_path, "new")
    (tmp_path / "current.json").write_text(json.dumps({"model": "new"}))
    done = resolve(tmp_path, "--current", "@CURRENT_MODEL@", "a b", "--out")
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"--current|{tmp_path}/new|a b|--out|"


def test_without_current_json_the_pinned_model_is_current(tmp_path):
    model(tmp_path, "pinned")
    done = resolve(tmp_path, "--model", "@CURRENT_MODEL@")
    assert done.stdout == f"--model|{tmp_path}/pinned|"


@pytest.mark.parametrize(
    "pointer", ['{"model": "../x"}', '{"model": ""}', "not json", '{"model": "missing"}']
)
def test_a_pointer_that_names_no_model_folder_stops_the_step(tmp_path, pointer):
    model(tmp_path, "pinned")
    (tmp_path / "current.json").write_text(pointer)
    done = resolve(tmp_path, "@CURRENT_MODEL@")
    assert done.returncode == 2
    assert done.stdout == ""
