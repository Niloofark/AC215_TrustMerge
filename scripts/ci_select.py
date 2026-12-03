"""Select GitHub Actions jobs from the files in the PR's merge result."""

import json
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import Literal, TypedDict

# Part, Actions check name, timeout in minutes. Keep the existing check names.
CHECKS = {
    "ingestion": ("Ingestion (pytest)", 15),
    "matching": ("Matching (pytest)", 15),
    "fusion": ("Fusion (pytest)", 15),
    "evaluation": ("Evaluation (pytest)", 15),
    "ml-workflow": ("ML workflow (pytest)", 15),
    "api": ("API (pytest, ruff)", 10),
    "worker": ("Worker (pytest)", 15),
    "frontend": ("Frontend (vitest, build)", 10),
    "compose": ("Compose (config)", 5),
}
# The same workflow works before and after the separate MCP PR lands.
if (Path(__file__).resolve().parents[1] / "containers" / "mcp").is_dir():
    CHECKS["mcp"] = ("MCP server (pytest and widget)", 10)

CONTAINERS = CHECKS.keys() - {"compose"}
STAGES = {"ingestion", "matching", "fusion"}
SystemSuite = Literal["none", "full"]


class Check(TypedDict):
    part: str
    name: str
    timeout: int
    coverage: bool


class Plan(TypedDict):
    checks: list[Check]
    component_suite: Literal["unit", "full"]
    system: SystemSuite


def select(paths: list[str]) -> Plan:
    parts: set[str] = set()
    for path in paths:
        p = PurePosixPath(path)
        if path.startswith("docs/shared_formats/"):
            parts.update(CHECKS)
        elif path.startswith("infra/cloud-run/") or path == ".github/workflows/pulumi.yml":
            # The Pulumi workflow checks these paths.
            continue
        elif path.startswith(("docs/screenshots/", "docs/evidence/")) or (
            p.suffix == ".md" and (len(p.parts) == 1 or p.parts[0] == "docs")
        ):
            continue
        elif (
            len(p.parts) >= 3
            and p.parts[0] == "containers"
            and p.parts[1] in CONTAINERS
        ):
            part = p.parts[1]
            if p.parts[2] == "tests":
                parts.add(part)
                continue
            affected = {part}
            if part in STAGES:
                affected.update({"worker", "ml-workflow"})
            if p.name == "jev_client.py" and part in {"matching", "fusion"}:
                affected.update({"matching", "fusion"})
            if part == "api" or path == "containers/frontend/openapi.json":
                affected.update({"api", "frontend"})
                if "mcp" in CHECKS:
                    affected.add("mcp")
            parts.update(affected)
        else:
            # Shared scripts, Compose, data, new components and unrecognized files.
            parts.update(CHECKS)
    return plan(parts, "none")


def plan(parts: set[str], system: SystemSuite) -> Plan:
    matrix: list[Check] = [
        {
            "part": part,
            "name": name,
            "timeout": timeout,
            "coverage": part not in {"frontend", "compose"},
        }
        for part, (name, timeout) in CHECKS.items()
        if part in parts
    ]
    return {
        "checks": matrix,
        "component_suite": "full" if system == "full" else "unit",
        "system": system,
    }


class WorkflowEvent(TypedDict, total=False):
    action: str


def for_event(name: str, event: WorkflowEvent, ref: str) -> Plan:
    if name == "workflow_dispatch" or ref == "refs/heads/milestone4":
        return plan(set(CHECKS), "full")
    if name == "push":
        return plan(set(CHECKS), "none")
    if event.get("action") == "ready_for_review":
        return plan(set(CHECKS), "full")
    # A PR checkout is a merge commit. Its first parent is the base for this run.
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", "--"],
        capture_output=True,
        check=False,
    )
    if diff.returncode:
        # If the base is unavailable, run unit checks for every part.
        return plan(set(CHECKS), "none")
    return select([os.fsdecode(p) for p in diff.stdout.split(b"\0") if p])


if __name__ == "__main__":
    selection = for_event(
        os.environ["GITHUB_EVENT_NAME"],
        json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()),
        os.environ["GITHUB_REF"],
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in selection.items():
            print(
                f"{key}={value if isinstance(value, str) else json.dumps(value)}",
                file=out,
            )
    print(json.dumps(selection, indent=2))
