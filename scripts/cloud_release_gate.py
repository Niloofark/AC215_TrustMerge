"""Verify that a merged release tree passed the pre-merge suite."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, TypedDict


def merged_pull_request(pulls: list[dict[str, Any]], commit: str) -> dict[str, Any]:
    matches = [
        pull
        for pull in pulls
        if pull["base"]["ref"] == "main"
        and pull["merged_at"]
        and pull["merge_commit_sha"] == commit
    ]
    if len(matches) != 1:
        raise ValueError(
            "The tested commit must be the result of a PR merged into main."
        )
    return matches[0]


def require_approval(root: str, pull: dict[str, Any]) -> None:
    pages = api(f"{root}/pulls/{pull['number']}/reviews", "--paginate", "--slurp")
    opinions: dict[str, dict[str, Any]] = {}
    for page in pages:
        # GitHub lists submitted reviews in chronological order.
        for review in page:
            user = review.get("user") or {}
            if (
                user.get("type") == "User"
                and user["id"] != pull["user"]["id"]
                and review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
                and review.get("submitted_at")
                and review["submitted_at"] <= pull["merged_at"]
            ):
                opinions[user["login"]] = review

    approved = False
    for login, review in opinions.items():
        if review["state"] == "DISMISSED":
            continue
        permission = api(f"{root}/collaborators/{login}/permission")["permission"]
        if permission not in {"write", "admin", "maintain"}:
            continue
        if review["state"] == "CHANGES_REQUESTED":
            raise ValueError("A teammate's request for changes is still open.")
        if review["commit_id"] == pull["head"]["sha"]:
            approved = True
    if not approved:
        raise ValueError(
            "A teammate with write access must approve the final PR commit before merge."
        )


# Production was verified at this commit before approval tracking began.
APPROVAL_BASE = "17d000659a3da8cdad741f580444c597b3153758"
CHECKPOINT = "approved-main-v1"


def pull_for_commit(root: str, commit: str) -> dict[str, Any]:
    pages = api(f"{root}/commits/{commit}/pulls", "--paginate", "--slurp")
    return merged_pull_request([pull for page in pages for pull in page], commit)


def reviewed_base(root: str, ancestors: list[str]) -> str:
    if APPROVAL_BASE not in ancestors:
        raise ValueError(
            "The release is missing the known production commit in its main history."
        )
    candidates = ancestors[: ancestors.index(APPROVAL_BASE)]
    if not candidates:
        return APPROVAL_BASE

    # Missing or expired checkpoints only cost extra review lookups.
    artifacts = api(f"{root}/actions/artifacts?name={CHECKPOINT}&per_page=100")[
        "artifacts"
    ]
    by_commit: dict[str, list[int]] = {}
    for artifact in artifacts:
        source = artifact.get("workflow_run") or {}
        if (
            artifact["name"] == CHECKPOINT
            and not artifact["expired"]
            and source.get("head_branch") == "main"
        ):
            by_commit.setdefault(source["head_sha"], []).append(source["id"])
    for sha in candidates:
        for run_id in by_commit.get(sha, []):
            run = api(f"{root}/actions/runs/{run_id}")
            if (
                run["event"] == "workflow_run"
                and run["path"] == ".github/workflows/cloud-run-release.yml"
                and run["head_branch"] == "main"
                and run["head_sha"] == sha
                and run["conclusion"] == "success"
            ):
                return sha
    return APPROVAL_BASE


def require_reviewed_history(root: str, commit: str, tree: str) -> None:
    ancestors = git("rev-list", "--first-parent", f"{commit}^1").splitlines()
    base = reviewed_base(root, ancestors)
    # A reviewed recovery PR can restore the exact approved files.
    if tree == git("rev-parse", f"{base}^{{tree}}"):
        return
    last_reviewed = base
    blocked = None
    for sha in reversed(ancestors[: ancestors.index(base)]):
        if blocked and git("rev-parse", f"{sha}^{{tree}}") != git(
            "rev-parse", f"{last_reviewed}^{{tree}}"
        ):
            continue
        try:
            require_approval(root, pull_for_commit(root, sha))
        except ValueError as error:
            if blocked is None:
                blocked = f"Unreviewed change on main at {sha}: {error}"
        else:
            last_reviewed, blocked = sha, None
    if blocked and tree != git("rev-parse", f"{last_reviewed}^{{tree}}"):
        raise ValueError(blocked)


def expected_proof(pull: dict[str, Any], tree: str) -> dict[str, str | int]:
    return {"pr": pull["number"], "head": pull["head"]["sha"], "tree": tree}


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def api(*args: str) -> Any:
    return json.loads(subprocess.check_output(["gh", "api", *args], text=True))


IMAGE_NAMES = {"api", "frontend", "mcp", "ms4-worker"}


def validate_images(images: Any) -> bool:
    return (
        isinstance(images, dict)
        and images.keys() == IMAGE_NAMES
        and all(
            isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value)
            for value in images.values()
        )
    )


class ReleaseProof(TypedDict):
    run: int
    candidate: str
    images: dict[str, str]


def read_proof(
    repository: str, run_id: int, expected: dict[str, str | int]
) -> ReleaseProof | None:
    with tempfile.TemporaryDirectory() as directory:
        download = subprocess.run(
            [
                "gh",
                "run",
                "download",
                str(run_id),
                "--repo",
                repository,
                "--name",
                "tested-merge-tree",
                "--dir",
                directory,
            ],
            capture_output=True,
            check=False,
        )
        if download.returncode:
            return None
        proof = Path(directory) / "tested-merge-tree.json"
        try:
            data = json.loads(proof.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or any(
            data.get(key) != value for key, value in expected.items()
        ):
            return None
        candidate = data.get("candidate")
        if (
            not isinstance(candidate, str)
            or not re.fullmatch(r"[0-9a-f]{40}", candidate)
            or not validate_images(data.get("images"))
        ):
            return None
        return {"run": run_id, "candidate": candidate, "images": data["images"]}


def verify(repository: str, commit: str) -> ReleaseProof | None:
    if commit != git("rev-parse", "HEAD"):
        raise ValueError("The checkout must match the tested commit.")
    root = f"repos/{repository}"
    current = api(f"{root}/git/ref/heads/main")["object"]["sha"]
    if commit != current:
        print("::notice::A newer commit is on main. Skipping this release.")
        return None

    pull = pull_for_commit(root, commit)
    require_approval(root, pull)
    tree = git("rev-parse", "HEAD^{tree}")
    require_reviewed_history(root, commit, tree)
    expected = expected_proof(pull, tree)
    runs = api(
        f"{root}/actions/workflows/pre-merge.yml/runs",
        "-X",
        "GET",
        "-f",
        "event=pull_request",
        "-f",
        "status=success",
        "-f",
        f"head_sha={expected['head']}",
        "-f",
        "per_page=20",
    )["workflow_runs"]
    for run in runs:
        if (
            run["conclusion"] == "success"
            and run["event"] == "pull_request"
            and run["head_sha"] == expected["head"]
        ):
            proof = read_proof(repository, run["id"], expected)
            if proof:
                print(
                    f"PR #{expected['pr']} passed pre-merge tests in run {run['id']}."
                )
                return proof
    raise ValueError("Pre-merge tests must pass on the exact tree merged into main.")


if __name__ == "__main__":
    try:
        release = verify(os.environ["GITHUB_REPOSITORY"], os.environ["RELEASE_SHA"])
    except (ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        print(f"release={str(release is not None).lower()}", file=output)
        if release:
            print(f"run={release['run']}", file=output)
            print(f"candidate={release['candidate']}", file=output)
            print(
                f"images={json.dumps(release['images'], separators=(',', ':'))}",
                file=output,
            )
