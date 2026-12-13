"""Decide whether a push to main retrains the calibrated confidence model (.github/workflows/retrain.yml).

The training pipeline (containers/ml-workflow, --training_pipeline) runs the ingestion, matching and fusion images
built from the pushed commit on the benchmark files in gs://trustmerge-data/bench/. So a push retrains when it
changes what the pipeline runs or reads:

- the code of ingestion, matching, fusion or the ML workflow (not only their tests or Markdown), or
- the benchmark inputs the pipeline reads: data/raw/madi/ and data/normalized/schema_mapping.csv. These are also
  uploaded again to the bucket first (`scripts/deploy.sh bench`).

The DVC pointers (data/matching.dvc, data/runs.dvc) are outputs of local runs, which the pipeline does not read, so
they do not start a retrain.
"""

import json
import os
import subprocess
from pathlib import PurePosixPath
from typing import TypedDict

PIPELINE_PARTS = ("ingestion", "matching", "fusion", "ml-workflow")
BENCH_INPUTS = ("data/raw/madi/", "data/normalized/schema_mapping.csv")


class Selection(TypedDict):
    retrain: bool
    bench: bool
    reasons: list[str]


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


def for_event(name: str, upload_bench: bool = False) -> Selection:
    if name == "workflow_dispatch":
        return {"retrain": True, "bench": upload_bench, "reasons": ["started by hand"]}
    # A push to main: compare with the commit before it (a merge commit's first parent is main before the merge)
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", "--"],
        capture_output=True,
        check=False,
    )
    if diff.returncode:
        # Without the parent, say why and retrain nothing: a retrain costs money, so it never starts by guess
        return {"retrain": False, "bench": False, "reasons": ["the previous commit is not available"]}
    return select([os.fsdecode(p) for p in diff.stdout.split(b"\0") if p])


if __name__ == "__main__":
    selection = for_event(
        os.environ["GITHUB_EVENT_NAME"], upload_bench=os.environ.get("UPLOAD_BENCH") == "true"
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        out.write(f"retrain={json.dumps(selection['retrain'])}\n")
        out.write(f"bench={json.dumps(selection['bench'])}\n")
    shown = selection["reasons"][:20]
    print("Retrain: " + ("yes" if selection["retrain"] else "no") + (f" ({', '.join(shown)})" if shown else ""))
