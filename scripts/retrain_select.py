"""Decide whether a push to main retrains the calibrated confidence model (.github/workflows/retrain.yml).

The training pipeline (containers/ml-workflow, --training_pipeline) runs the ingestion, matching and fusion images
built from the pushed commit on the benchmark files in gs://trustmerge-data/bench/. So a push retrains when it
changes what the pipeline runs or reads:

- the code of ingestion, matching, fusion or the ML workflow (not only their tests or Markdown), or
- the benchmark inputs the pipeline reads: data/raw/madi/ and data/normalized/schema_mapping.csv. These are also
  uploaded again to the bucket first (`scripts/deploy.sh bench`).

The DVC pointers (data/matching.dvc, data/runs.dvc) are outputs of local runs, which the pipeline does not read, so
they do not start a retrain.

A push is compared with the commit main pointed at before it (github.event.before, in BEFORE), so a push of several
commits counts the files of all of them; without that commit (a new branch, or history it cannot see) it falls back to
the pushed commit's first parent.

It also checks that this commit's fusion-gate writes what the pipeline's Gate and Promote steps use (--out, and the
"decision" field; PR #98). Without them every Gate step would fail, so the workflow trains nothing (gate_ready).
"""

import json
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import TypedDict

PIPELINE_PARTS = ("ingestion", "matching", "fusion", "ml-workflow")
BENCH_INPUTS = ("data/raw/madi/", "data/normalized/schema_mapping.csv")
GATE = Path(__file__).resolve().parents[1] / "containers" / "fusion" / "src" / "fusion_engine" / "gate.py"
NO_COMMIT = "0" * 40


class Selection(TypedDict):
    retrain: bool
    bench: bool
    reasons: list[str]


def gate_ready(gate: Path = GATE) -> bool:
    """Whether fusion-gate takes --out and writes a "decision", as the Gate and Promote steps need."""
    try:
        text = gate.read_text(encoding="utf-8")
    except OSError:
        return False
    return '"--out"' in text and '"decision"' in text


def changed_files(before: str = "") -> list[str] | None:
    """The files a push changed: since `before` when git has it, else since HEAD's first parent; None if neither."""
    bases = ([before] if before and before != NO_COMMIT else []) + ["HEAD^1"]
    for base in bases:
        diff = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"],
            capture_output=True,
            check=False,
        )
        if not diff.returncode:
            return [os.fsdecode(p) for p in diff.stdout.split(b"\0") if p]
    return None


def select(paths: list[str]) -> Selection:
    reasons: list[str] = []
    bench = False
    for path in paths:
        p = PurePosixPath(path)
        if path.startswith(BENCH_INPUTS):
            bench = True
            reasons.append(path)
        elif (
            len(p.parts) >= 3
            and p.parts[0] == "containers"
            and p.parts[1] in PIPELINE_PARTS
            and p.parts[2] != "tests"
            and p.suffix != ".md"
        ):
            reasons.append(path)
    return {"retrain": bool(reasons), "bench": bench, "reasons": sorted(reasons)}


def for_event(name: str, upload_bench: bool = False, before: str = "") -> Selection:
    if name == "workflow_dispatch":
        return {"retrain": True, "bench": upload_bench, "reasons": ["started by hand"]}
    paths = changed_files(before)
    if paths is None:
        # Without the previous commit, say why and retrain nothing: a retrain costs money, so it never starts by guess
        return {"retrain": False, "bench": False, "reasons": ["the previous commit is not available"]}
    return select(paths)


if __name__ == "__main__":
    selection = for_event(
        os.environ["GITHUB_EVENT_NAME"],
        upload_bench=os.environ.get("UPLOAD_BENCH") == "true",
        before=os.environ.get("BEFORE", ""),
    )
    ready = gate_ready()
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        out.write(f"retrain={json.dumps(selection['retrain'])}\n")
        out.write(f"bench={json.dumps(selection['bench'])}\n")
        out.write(f"gate_ready={json.dumps(ready)}\n")
    if not ready:
        print("fusion-gate here has no --out or no decision field (PR #98): the Gate step would fail, so nothing trains")
    shown = selection["reasons"][:20]
    print("Retrain: " + ("yes" if selection["retrain"] else "no") + (f" ({', '.join(shown)})" if shown else ""))
