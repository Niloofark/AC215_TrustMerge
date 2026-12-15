"""Verify that a merged release tree passed the pre-merge suite."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, TypedDict


def merged_pull_request(
    pulls: list[dict[str, Any]], commit: str, later_main: set[str] | None = None
) -> dict[str, Any]:
    matches = [
        pull for pull in pulls if pull["base"]["ref"] == "main" and pull["merged_at"]
    ]
    exact = [pull for pull in matches if pull["merge_commit_sha"] == commit]
    if len(exact) == 1:
        return exact[0]
    # A rebase adds several commits; GitHub links each to the PR that introduced it.
    matches = [
        pull
        for pull in matches
        if later_main and pull["merge_commit_sha"] in later_main
    ]
    if exact or len(matches) != 1:
        raise ValueError(
            "The tested commit must be the result of a PR merged into main."
        )
    return matches[0]


def can_review(root: str, login: str, user_id: int | None = None) -> bool:
    try:
        access = api(f"{root}/collaborators/{login}/permission")
    except subprocess.CalledProcessError as error:
        try:
            response = json.loads(error.output or "{}")
        except ValueError:
            raise error from None
        if isinstance(response, dict) and str(response.get("status")) == "404":
            return False
        raise
    return access["permission"] in {"write", "admin"} and (
        user_id is None or access["user"]["id"] == user_id
    )


# GitHub account ID for farzingkh. A login can be renamed or reused.
SELF_APPROVER_ID = 12436700

APPROVAL_COMMENTS = """
query($owner: String!, $repo: String!, $pr: Int!, $endCursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      comments(first: 100, after: $endCursor) {
        nodes { author { ... on User { databaseId login } } body createdAt lastEditedAt isMinimized }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


def independent_writer(root: str, number: int, user_id: int) -> bool:
    pages = api(f"{root}/pulls/{number}/commits?per_page=100", "--paginate", "--slurp")
    commits = [commit for page in pages for commit in page]
    # GitHub caps the PR commits endpoint at 250 entries.
    if not commits or len(commits) >= 250:
        return False
    return all(
        (commit.get(role) or {}).get("id") not in (None, user_id)
        for commit in commits
        for role in ("author", "committer")
    )


def comment_approved_release(
    root: str, pull: dict[str, Any], history_command: str | None
) -> bool:
    author = pull["user"]
    owner, repo = root.removeprefix("repos/").split("/")
    pages = api(
        "graphql",
        "--paginate",
        "--slurp",
        "-f",
        f"query={APPROVAL_COMMENTS}",
        "-f",
        f"owner={owner}",
        "-f",
        f"repo={repo}",
        "-F",
        f"pr={pull['number']}",
    )
    for page in pages:
        comments = page["data"]["repository"]["pullRequest"]["comments"]["nodes"]
        for comment in comments:
            if (
                comment["lastEditedAt"] is not None
                or comment["isMinimized"] is not False
            ):
                continue
            user = comment["author"] or {}
            user_id = user.get("databaseId")
            body = comment["body"].strip()
            if (
                author["id"] == user_id == SELF_APPROVER_ID
                and body == f"/approve-release {pull['head']['sha']}"
                and can_review(root, author["login"])
            ):
                return True
            if (
                history_command
                and body == history_command
                and user_id
                and user_id != author["id"]
                and comment["createdAt"] > pull["merged_at"]
                and can_review(root, user["login"], user_id)
                and independent_writer(root, pull["number"], user_id)
            ):
                print(f"PR #{pull['number']} history approved by {user['login']}.")
                return True
    return False


def require_approval(
    root: str, pull: dict[str, Any], *, historical: bool = False
) -> None:
    pages = api(f"{root}/pulls/{pull['number']}/reviews", "--paginate", "--slurp")
    opinions: dict[str, dict[str, Any]] = {}
    after_merge: dict[str, str] = {}
    for page in pages:
        # GitHub lists submitted reviews in chronological order.
        for review in page:
            user = review.get("user") or {}
            if (
                user.get("type") == "User"
                and user["id"] != pull["user"]["id"]
                and review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
                and review.get("submitted_at")
            ):
                if review["submitted_at"] <= pull["merged_at"]:
                    opinions[user["login"]] = review
                else:
                    after_merge[user["login"]] = review["state"]

    approved = False
    for login, review in opinions.items():
        if review["state"] == "DISMISSED" or not can_review(root, login):
            continue
        if review["state"] == "CHANGES_REQUESTED":
            raise ValueError("A teammate's request for changes is still open.")
        if review["commit_id"] == pull["head"]["sha"]:
            approved = True
    if approved:
        return
    message = f"PR #{pull['number']} needs release approval for {pull['head']['sha']}."
    history_command = None
    if historical:
        history_command = f"/approve-release-history {pull['merge_commit_sha']}"
        message += f" A writer who neither opened nor committed to that PR can comment: {history_command}"
    if historical or pull["user"]["id"] == SELF_APPROVER_ID:
        for login, state in after_merge.items():
            if state == "CHANGES_REQUESTED" and can_review(root, login):
                raise ValueError(
                    "A teammate's post-merge request for changes is still open."
                )
        if comment_approved_release(root, pull, history_command):
            return
    if pull["user"]["id"] == SELF_APPROVER_ID:
        command = f"/approve-release {pull['head']['sha']}"
        message += f" As the author, post a new PR comment containing only: {command}"
    if not historical:
        message += " A teammate with write access can approve before merge."
    raise ValueError(message)


# Production was verified at this commit before approval tracking began.
APPROVAL_BASE = "17d000659a3da8cdad741f580444c597b3153758"
CHECKPOINT = "approved-main-v1"


def pull_for_commit(
    root: str, commit: str, later_main: set[str] | None = None
) -> dict[str, Any]:
    pages = api(f"{root}/commits/{commit}/pulls", "--paginate", "--slurp")
    return merged_pull_request(
        [pull for page in pages for pull in page], commit, later_main
    )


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
    approved_tree = git("rev-parse", f"{base}^{{tree}}")
    if tree == approved_tree:
        return
    blocked = None
    outstanding = ancestors[: ancestors.index(base)]
    later_main = {commit, *outstanding}
    for sha in reversed(outstanding):
        later_main.remove(sha)
        merged_tree = git("rev-parse", f"{sha}^{{tree}}")
        if blocked and merged_tree != approved_tree:
            continue
        try:
            pull = pull_for_commit(root, sha, later_main)
            if pull["merge_commit_sha"] != sha:
                continue  # The approval check belongs to this PR's final commit.
            require_approval(root, pull, historical=True)
        except ValueError as error:
            if blocked is None:
                blocked = f"Unreviewed change on main at {sha}: {error}"
        else:
            approved_tree, blocked = merged_tree, None
    if blocked and tree != approved_tree:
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
