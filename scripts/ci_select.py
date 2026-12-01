"""Select GitHub Actions jobs from the files in the PR's merge result."""

import json
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import TypedDict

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
CONTAINERS = CHECKS.keys() - {"compose"}
# ML workflow has a dev shell but no Compose service.
IMAGES = CONTAINERS - {"ml-workflow"}
STAGES = {"ingestion", "matching", "fusion"}
SETUP = {
    "Dockerfile",
    "docker-shell.sh",
    "docker-entrypoint.sh",
    ".dockerignore",
    "Dockerfile.dockerignore",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "package.json",
    "package-lock.json",
}


class Check(TypedDict):
    part: str
    name: str
    timeout: int
    coverage: bool


class Plan(TypedDict):
    checks: list[Check]
    arm: list[str]
    images: list[str]
    system: str


def needs_recovery_suite(part: str, path: PurePosixPath) -> bool:
    relative = path.relative_to(PurePosixPath("containers") / part)
    if part == "frontend":
        job_files = ("job", "status", "upload", "routes", "client", "app.")
        return relative.parts[0] != "src" or any(
            word in path.name.lower() for word in job_files
        )
    if part == "api":
        return (
            "jobs" in relative.parts
            or path.name.startswith("test_jobs")
            or path.name in {"main.py", "settings.py"}
            or relative.parts[0] in SETUP
            or relative.parts[:2] == ("tests", "system")
        )
    return part in STAGES or part == "worker"


def select(paths: list[str], *, full: bool = False, release: bool = False) -> Plan:
    parts, arm = set(), set()
    system = "none"
    for path in paths:
        p = PurePosixPath(path)
        if path.startswith("docs/shared_formats/"):
            parts.update(CHECKS)
            system = "full"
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
            affected = {part}
            if part in STAGES:
                affected.update({"worker", "ml-workflow"})
            if p.name == "jev_client.py" and part in {"matching", "fusion"}:
                affected.update({"matching", "fusion"})
            if part == "api" or path == "containers/frontend/openapi.json":
                affected.update({"api", "frontend"})
            parts.update(affected)
            if len(p.parts) == 3 and p.name in SETUP:
                arm.add(part)
                if part in STAGES:
                    arm.add("worker")
            if needs_recovery_suite(part, p):
                system = "full"
            elif part in {"api", "frontend"} and system == "none":
                system = "quick"
        else:
            # Shared scripts, Compose, data, new components and unrecognized files.
            parts.update(CHECKS)
            system = "full"
            if (
                path == "docker-compose.yml"
                or path == ".gitattributes"
                or path.startswith((".github/", "scripts/"))
                or len(p.parts) >= 2
                and p.parts[0] == "containers"
            ):
                arm.update(CONTAINERS)

    if full or release:
        parts.update(CHECKS)
        system = "full"
    if release:
        arm.update(CONTAINERS)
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
        "arm": sorted(arm),
        "images": sorted(arm & IMAGES),
        "system": system,
    }


class PullRequestState(TypedDict):
    draft: bool


class WorkflowEvent(TypedDict, total=False):
    # GitHub includes pull_request on PR events and before on pushes.
    pull_request: PullRequestState
    before: str


def for_event(name: str, event: WorkflowEvent, ref: str) -> Plan:
    if name == "workflow_dispatch" or ref == "refs/heads/milestone4":
        return select([], release=True)
    if name == "pull_request":
        # checkout fetches the merge commit. Its first parent is the exact base it was tested against.
        before = "HEAD^1"
        full = not event["pull_request"]["draft"]
    elif name == "push":
        before = event["before"]
        full = True
    else:
        return select([], release=True)
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", before, "HEAD", "--"],
        capture_output=True,
        check=False,
    )
    if diff.returncode:
        # A new branch or force-push can make the previous commit unavailable.
        return select([], release=True)
    return select([os.fsdecode(p) for p in diff.stdout.split(b"\0") if p], full=full)


if __name__ == "__main__":
    plan = for_event(
        os.environ["GITHUB_EVENT_NAME"],
        json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()),
        os.environ["GITHUB_REF"],
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in plan.items():
            print(
                f"{key}={value if isinstance(value, str) else json.dumps(value)}",
                file=out,
            )
    print(json.dumps(plan, indent=2))
