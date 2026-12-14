"""The promote step: after the Gate step accepts a newly trained confidence model, make it the one in use.

Like the course's cheese-app (src/deployment/ml), which trains into models/<run>/ and then points models/latest at
the new run, the training job here writes gs://trustmerge-models/<stamp>_tuned_validation_pipeline__logreg/, the
Gate step (`fusion-gate`, in the fusion image) writes gate.json into that folder, and this step:

1. reads <model>/gate.json and stops, changing nothing, unless its decision is "deploy";
2. rewrites gs://trustmerge-models/current.json in one step: which model is current, the gate's decision, the commit
   and the time, and the model it replaced (for a rollback with `scripts/deploy.sh promote <model>`).

Nothing is copied: model folders are never changed after training, and every reader resolves current.json to the
folder it names when it starts (RESOLVE_CURRENT in cli.py for the upload pipeline's fusion and the gate). So a reader
sees the old model or the new one, never a half-copied folder, and a failed promotion leaves the old pointer.

The pipeline only runs this step after Gate succeeded (fusion-gate exits non-zero when it rejects a model, which
fails the Gate step and skips this one), and the step checks gate.json itself as well, so a model is never promoted
without a gate decision. It runs as a lightweight Python component on python:3.12-slim with only the standard
library, through the same /gcs/ mount as every other step.
"""

from kfp import dsl


@dsl.component(base_image="python:3.12-slim")
def promote_model(model_dir: str, models_root: str, commit: str) -> str:
    import json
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

    if model.parent != root:
        raise RuntimeError(f"{model} is not a model folder in {root}")

    bucket = root.name  # /gcs/<bucket>
    record = {
        "model": model.name,
        "path": f"gs://{bucket}/{model.name}",
        "gate": gate,
        "commit": commit,
        "promoted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "previous": previous,
    }
    # One object write: a reader gets the whole old pointer or the whole new one
    staging = root / "current.json.tmp"
    staging.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    staging.replace(pointer)
    print(f"Promoted {model.name} (previous: {previous}): gs://{bucket}/current.json names it")
    return model.name
