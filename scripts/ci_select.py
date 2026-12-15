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
    "api": ("API (pytest, ruff)", 15),
    "worker": ("Worker (pytest)", 35),
    "frontend": ("Frontend (vitest, build)", 15),
    "compose": ("Compose (config)", 5),
}
# The same workflow works before and after the separate MCP PR lands.
if (Path(__file__).resolve().parents[1] / "containers" / "mcp").is_dir():
    CHECKS["mcp"] = ("MCP server (pytest and widget)", 15)

CONTAINERS = CHECKS.keys() - {"compose"}
STAGES = {"ingestion", "matching", "fusion"}
SystemSuite = Literal["none", "full"]
ComponentSuite = Literal["unit", "full"]
# Every PR update runs these parts' full suites, so the exposed API gets integration tests.
PR_FULL = frozenset({"api"})


class Check(TypedDict):
    part: str
    name: str
    timeout: int
    image: str
    coverage: bool
    suite: ComponentSuite


class Plan(TypedDict):
    runtime: list[Check]
    components: list[Check]
    component_suite: ComponentSuite
    system: SystemSuite


def select(paths: list[str]) -> Plan:
    """Parts a diff touches; for_event adds PR_FULL on PR updates."""
    return plan(changed_parts(paths), "none")


def changed_parts(paths: list[str]) -> set[str]:
    parts: set[str] = set()
    for path in paths:
        p = PurePosixPath(path)
        if path.startswith("docs/shared_formats/"):
            parts.update(CHECKS)
        elif (
            path.startswith(("infra/cloud-run/", "infra/gke/"))
            or path == ".github/workflows/pulumi.yml"
        ):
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
    return parts


RUNTIME_IMAGES = {
    "api": "api",
    "frontend": "frontend",
    "mcp": "mcp",
    "worker": "ms4-worker",
}


def plan(
    parts: set[str], system: SystemSuite, full: frozenset[str] = frozenset()
) -> Plan:
    component_suite: ComponentSuite = "full" if system == "full" else "unit"
    matrix: list[Check] = [
        {
            "part": part,
            "name": name,
            "timeout": timeout,
            "image": f"runtime-{RUNTIME_IMAGES[part]}"
            if part in RUNTIME_IMAGES
            else ("" if part == "compose" else f"dev-{part}"),
            "coverage": part not in {"frontend", "compose"},
            "suite": "full" if part in full else component_suite,
        }
        for part, (name, timeout) in CHECKS.items()
        if part in parts
    ]
    return {
        "runtime": [row for row in matrix if row["part"] in RUNTIME_IMAGES],
        "components": [row for row in matrix if row["part"] not in RUNTIME_IMAGES],
        "component_suite": component_suite,
        "system": system,
    }


def for_event(name: str, ref: str, *, pre_merge: bool = False) -> Plan:
    if pre_merge or name == "workflow_dispatch" or ref == "refs/heads/milestone4":
        return plan(set(CHECKS), "full")
    if name == "push":
        return plan(set(), "none")
    # A PR checkout is a merge commit. Its first parent is the base for this run.
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", "--"],
        capture_output=True,
        check=False,
    )
    if diff.returncode:
        # If the base is unavailable, run every part, with the PR_FULL parts in full.
        return plan(set(CHECKS), "none", PR_FULL)
    paths = [os.fsdecode(p) for p in diff.stdout.split(b"\0") if p]
    return plan(changed_parts(paths) | PR_FULL, "none", PR_FULL)


if __name__ == "__main__":
    selection = for_event(
        os.environ["GITHUB_EVENT_NAME"],
        os.environ["GITHUB_REF"],
        pre_merge=os.environ.get("PRE_MERGE") == "true",
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in selection.items():
            print(
                f"{key}={value if isinstance(value, str) else json.dumps(value)}",
                file=out,
            )
    print(json.dumps(selection, indent=2))
