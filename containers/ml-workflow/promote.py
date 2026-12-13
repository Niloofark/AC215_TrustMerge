"""The promote step: after the Gate step accepts a newly trained confidence model, make it the one in use.

Like the course's cheese-app (src/deployment/ml), which trains into models/<run>/ and then points models/latest at
the new run, the training job here writes gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/, the
Gate step (`fusion-gate`, in the fusion image) writes gate.json into that folder, and this step:

1. reads <model>/gate.json and stops, changing nothing, unless its decision is "deploy";
2. copies the model folder to gs://trustmerge-models/current/ (the folder the upload pipeline's calibrated fusion
   reads, and the worker reads at /data/models/current when it is there);
3. writes gs://trustmerge-models/current.json last: which model is current, the gate's decision, the commit and the
   time, and the model it replaced (for a rollback with `scripts/deploy.sh promote <model>`).

The pipeline only runs this step after Gate succeeded (fusion-gate exits non-zero when it rejects a model, which
fails the Gate step and skips this one), and the step checks gate.json itself as well, so a model is never promoted
without a gate decision. It runs as a lightweight Python component on python:3.12-slim with only the standard
library, through the same /gcs/ mount as every other step.
"""

from kfp import dsl


@dsl.component(base_image="python:3.12-slim")
def promote_model(model_dir: str, models_root: str, commit: str) -> str:
    import json
    import shutil
    from datetime import UTC, datetime
    from pathlib import Path

    model, root = Path(model_dir), Path(models_root)
    gate_file = model / "gate.json"
    if not gate_file.is_file():
        raise RuntimeError(f"{gate_file} not found: the Gate step has to run before Promote")
    gate = json.loads(gate_file.read_text(encoding="utf-8"))
    if gate.get("decision") != "deploy":
        print(
            f"Not promoted: the gate's decision for {model.name} is {gate.get('decision')!r}: {gate.get('reason')}"
        )
        return ""
    if not (model / "model.json").is_file():
        raise RuntimeError(f"{model} has no model.json: not a model folder from fusion-train")

    pointer = root / "current.json"
    previous = None
    if pointer.is_file():
        previous = json.loads(pointer.read_text(encoding="utf-8")).get("model")

    # Cloud Storage has no folder rename, so the current folder is replaced in place: remove it, then copy. The
    # pointer is written last, so current.json never names a model before its files are in current/.
    current = root / "current"
    if current.exists():
        shutil.rmtree(current)
    shutil.copytree(model, current)

    bucket = root.name  # /gcs/<bucket>
    record = {
        "model": model.name,
        "path": f"gs://{bucket}/{model.name}",
        "current": f"gs://{bucket}/current",
        "gate": gate,
        "commit": commit,
        "promoted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "previous": previous,
    }
    staging = root / "current.json.tmp"
    staging.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    staging.replace(pointer)
    print(f"Promoted {model.name} (previous: {previous}); gs://{bucket}/current/ now holds it")
    return model.name
