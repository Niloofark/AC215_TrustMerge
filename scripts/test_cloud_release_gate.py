import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cloud_release_gate import (
    APPROVAL_BASE,
    APPROVAL_COMMENTS,
    CHECKPOINT,
    SELF_APPROVER_ID,
    merged_pull_request,
    read_proof,
    require_approval,
    require_reviewed_history,
    reviewed_base,
    verify,
)


def comments(*nodes):
    return {"data": {"repository": {"pullRequest": {"comments": {"nodes": nodes}}}}}


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.images = {
            name: "sha256:" + char * 64
            for name, char in zip(
                ("api", "frontend", "mcp", "ms4-worker"), "abcd", strict=True
            )
        }
        self.proof = {"run": 9, "candidate": "a" * 40, "images": self.images}
        self.commits = [[{"author": {"id": 100}, "committer": {"id": 456}}]]
        self.pull = {
            "number": 83,
            "user": {"id": 100},
            "base": {"ref": "main"},
            "head": {"sha": "pr-head"},
            "merged_at": "2026-12-02T20:00:00Z",
            "merge_commit_sha": "release-commit",
        }

        self.review = {
            "user": {"type": "User", "login": "teammate", "id": 123},
            "commit_id": "pr-head",
            "submitted_at": "2026-12-02T19:59:00Z",
            "state": "APPROVED",
        }

    @patch("cloud_release_gate.api")
    def test_approval_requires_a_current_independent_writer(self, api):
        for reviews, permission in [
            ([], "write"),
            ([dict(self.review, commit_id="older")], "write"),
            ([dict(self.review, user={"type": "Bot"})], "admin"),
            ([dict(self.review, user={"type": "User", "id": 100})], "admin"),
            ([self.review], "read"),
            ([dict(self.review, submitted_at="2026-12-02T21:00:00Z")], "write"),
            ([self.review, dict(self.review, state="DISMISSED")], "write"),
            ([self.review, dict(self.review, state="CHANGES_REQUESTED")], "write"),
        ]:
            with self.subTest(reviews=reviews, permission=permission):
                api.side_effect = [[reviews], {"permission": permission}]
                with self.assertRaises(ValueError):
                    require_approval("repos/owner/repo", self.pull)

    @patch("cloud_release_gate.api")
    def test_author_release_comment(self, api):
        pull = dict(self.pull, user={"id": SELF_APPROVER_ID, "login": "farzingkh"})
        comment = {
            "author": {"databaseId": SELF_APPROVER_ID},
            "body": "/approve-release pr-head",
            "lastEditedAt": None,
            "isMinimized": False,
        }

        def page(nodes):
            return {
                "data": {"repository": {"pullRequest": {"comments": {"nodes": nodes}}}}
            }

        for changes, permission, allowed in [
            ({}, "write", True),
            ({}, "read", False),
            ({"isMinimized": True}, "write", False),
            ({"body": "/approve-release older"}, "write", False),
            ({"body": "> /approve-release pr-head"}, "write", False),
            ({"lastEditedAt": "2026-12-02T22:00:00Z"}, "write", False),
            ({"author": {"databaseId": 456}}, "admin", False),
            ({"author": None}, "admin", False),
        ]:
            with self.subTest(changes=changes, permission=permission):
                api.side_effect = [
                    [[]],
                    [page([]), page([comment | changes])],
                    {"permission": permission},
                ]
                if allowed:
                    require_approval("repos/owner/repo", pull)
                    api.assert_any_call(
                        "graphql",
                        "--paginate",
                        "--slurp",
                        "-f",
                        f"query={APPROVAL_COMMENTS}",
                        "-f",
                        "owner=owner",
                        "-f",
                        "repo=repo",
                        "-F",
                        "pr=83",
                    )
                    api.assert_called_with(
                        "repos/owner/repo/collaborators/farzingkh/permission"
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "/approve-release pr-head"):
                        require_approval("repos/owner/repo", pull)

    @patch("cloud_release_gate.api")
    def test_history_comment_is_for_one_prior_merge_only(self, api):
        merge = "b" * 40
        pull = dict(self.pull, merge_commit_sha=merge)
        comment = {
            "author": {"databaseId": 123, "login": "teammate"},
            "body": f"/approve-release-history {merge}",
            "createdAt": "2026-12-03T00:00:00Z",
            "lastEditedAt": None,
            "isMinimized": False,
        }
        writer = {"permission": "write", "user": {"id": 123}}
        api.side_effect = [[[]], [comments(), comments(comment)], writer, self.commits]
        require_approval("repos/owner/repo", pull, historical=True)
        api.assert_any_call("repos/owner/repo/collaborators/teammate/permission")
        for role in ("author", "committer"):
            for identity in (None, {"id": 123}):
                later = self.commits[0][0] | {role: identity}
                api.side_effect = [
                    [[]],
                    [comments(comment)],
                    writer,
                    [*self.commits, [later]],
                ]
                with self.assertRaisesRegex(ValueError, "needs release approval"):
                    require_approval("repos/owner/repo", pull, historical=True)
        for commits in ([[]], [self.commits[0] * 250]):
            api.side_effect = [[[]], [comments(comment)], writer, commits]
            with self.assertRaisesRegex(ValueError, "needs release approval"):
                require_approval("repos/owner/repo", pull, historical=True)
        author = {"id": SELF_APPROVER_ID, "login": "farzingkh"}
        old = comment | {
            "author": {"databaseId": SELF_APPROVER_ID},
            "body": "/approve-release pr-head",
        }
        api.side_effect = [
            [[]],
            [comments(old, comment)],
            {"permission": "read"},
            writer,
            self.commits,
        ]
        require_approval("repos/owner/repo", dict(pull, user=author), historical=True)
        for changes, access in [
            (
                {"author": {"databaseId": 100, "login": "author"}},
                {"permission": "admin", "user": {"id": 100}},
            ),
            ({"author": None}, writer),
            ({"author": {}}, writer),
            ({"body": "/approve-release-history " + "a" * 40}, writer),
            ({"body": comment["body"] + " yes"}, writer),
            ({"createdAt": pull["merged_at"]}, writer),
            ({"lastEditedAt": "2026-12-03T01:00:00Z"}, writer),
            ({"isMinimized": True}, writer),
            ({}, dict(writer, permission="read")),
            ({}, dict(writer, user={"id": 999})),
        ]:
            with self.subTest(changes=changes, access=access):
                api.side_effect = [[[]], [comments(comment | changes)], access]
                with self.assertRaisesRegex(ValueError, "needs release approval"):
                    require_approval("repos/owner/repo", pull, historical=True)
        api.side_effect = [[[]], [comments(comment)], writer]
        with self.assertRaisesRegex(ValueError, "needs release approval"):
            require_approval("repos/owner/repo", pull)

    @patch("cloud_release_gate.api")
    def test_history_comment_cannot_override_a_request_for_changes(self, api):
        for time in ["2026-12-02T19:59:00Z", "2026-12-02T21:00:00Z"]:
            request = dict(self.review, state="CHANGES_REQUESTED", submitted_at=time)
            api.side_effect = [[[request]], {"permission": "write"}]
            with self.assertRaisesRegex(ValueError, "request for changes"):
                require_approval("repos/owner/repo", self.pull, historical=True)

    @patch("cloud_release_gate.api")
    def test_other_pr_authors_cannot_use_comment_approval(self, api):
        api.return_value = [[]]
        with self.assertRaisesRegex(ValueError, "teammate"):
            require_approval("repos/owner/repo", self.pull)
        api.assert_called_once_with(
            "repos/owner/repo/pulls/83/reviews", "--paginate", "--slurp"
        )

    @patch("cloud_release_gate.api")
    def test_author_comment_cannot_clear_changes_requested(self, api):
        pull = dict(self.pull, user={"id": SELF_APPROVER_ID, "login": "farzingkh"})
        for time in ["2026-12-02T19:59:00Z", "2026-12-02T21:00:00Z"]:
            with self.subTest(time=time):
                api.reset_mock()
                request = dict(
                    self.review, state="CHANGES_REQUESTED", submitted_at=time
                )
                api.side_effect = [[[request]], {"permission": "write"}]
                with self.assertRaisesRegex(ValueError, "request for changes"):
                    require_approval("repos/owner/repo", pull)
                self.assertEqual(api.call_count, 2)

    @patch("cloud_release_gate.api")
    def test_paginated_review_replaced_by_approval_then_comment(self, api):
        api.side_effect = [
            [
                [dict(self.review, state="CHANGES_REQUESTED")],
                [self.review, dict(self.review, state="COMMENTED")],
            ],
            {"permission": "write"},
        ]
        require_approval("repos/owner/repo", self.pull)
        api.assert_any_call(
            "repos/owner/repo/pulls/83/reviews", "--paginate", "--slurp"
        )
        api.assert_called_with("repos/owner/repo/collaborators/teammate/permission")

    @patch("cloud_release_gate.api")
    def test_missing_reviewer_does_not_count_and_api_outages_fail_closed(self, api):
        for status, exception in [
            ("404", ValueError),
            ("503", subprocess.CalledProcessError),
        ]:
            with self.subTest(status=status):
                api.side_effect = [
                    [[self.review]],
                    subprocess.CalledProcessError(
                        1, "gh", output=json.dumps({"status": status})
                    ),
                ]
                with self.assertRaises(exception):
                    require_approval("repos/r", self.pull)

    def test_release_requires_the_actual_main_merge(self):
        self.assertEqual(merged_pull_request([self.pull], "release-commit"), self.pull)
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request([self.pull], "direct-push")
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request(
                [{**self.pull, "base": {"ref": "staging"}}], "release-commit"
            )

    @patch("cloud_release_gate.api")
    def test_checkpoint_must_come_from_the_successful_release_workflow(self, api):
        artifact = {
            "name": CHECKPOINT,
            "expired": False,
            "workflow_run": {"head_branch": "main", "head_sha": "middle", "id": 1},
        }
        release = {
            "path": ".github/workflows/cloud-run-release.yml",
            "event": "workflow_run",
            "head_branch": "main",
            "head_sha": "middle",
            "conclusion": "success",
        }
        for changes, expected in [
            ({}, "middle"),
            ({"event": "pull_request"}, APPROVAL_BASE),
            ({"path": ".github/workflows/tests.yml"}, APPROVAL_BASE),
            ({"head_sha": "other"}, APPROVAL_BASE),
            ({"conclusion": "skipped"}, APPROVAL_BASE),
        ]:
            api.side_effect = [{"artifacts": [artifact]}, release | changes]
            self.assertEqual(
                reviewed_base("repos/r", ["middle", APPROVAL_BASE]), expected
            )
        with self.assertRaisesRegex(ValueError, "missing"):
            reviewed_base("repos/r", ["unrelated"])

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_history_checks_each_merge_independently(self, git, api):
        first, second = "a" * 40, "b" * 40
        comment = {
            "author": {"databaseId": 123, "login": "teammate"},
            "body": f"/approve-release-history {first}",
            "createdAt": "2026-12-03T00:00:00Z",
            "lastEditedAt": None,
            "isMinimized": False,
        }
        writer = {"permission": "admin", "user": {"id": 123}}
        for command in [first, second]:
            git.side_effect = [
                f"{second}\n{first}\n{APPROVAL_BASE}",
                "base-tree",
                "first-tree",
                "second-tree",
            ]
            api.side_effect = [
                {"artifacts": []},
                [[dict(self.pull, merge_commit_sha=first)]],
                [[]],
                [comments(comment)],
                writer,
                self.commits,
                [[dict(self.pull, number=84, merge_commit_sha=second)]],
                [[]],
                [comments(dict(comment, body=f"/approve-release-history {command}"))],
                writer,
                self.commits,
            ]
            if command == first:
                with self.assertRaisesRegex(
                    ValueError, "PR #84 needs release approval"
                ):
                    require_reviewed_history("repos/owner/repo", "release", "new-tree")
            else:
                require_reviewed_history("repos/owner/repo", "release", "new-tree")

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_unapproved_ancestor_blocks_later_approved_changes(self, git, api):
        git.side_effect = [
            f"between\n{APPROVAL_BASE}",
            "original-tree",
            "unapproved-tree",
        ]
        api.side_effect = [
            {"artifacts": []},
            [[dict(self.pull, merge_commit_sha="between")]],
            [[]],
            [comments()],
        ]
        with self.assertRaisesRegex(ValueError, "Unreviewed change on main at between"):
            require_reviewed_history("repos/owner/repo", "release", "changed-tree")

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_approved_intermediate_merge_cannot_clear_unreviewed_changes(
        self, git, api
    ):
        git.side_effect = [f"B\nA\n{APPROVAL_BASE}", "base-tree", "A-tree", "B-tree"]
        api.side_effect = [
            {"artifacts": []},
            [[dict(self.pull, merge_commit_sha="A")]],
            [[]],
            [comments()],
            [[dict(self.pull, merge_commit_sha="B")]],
            [[self.review]],
            {"permission": "write"},
        ]
        with self.assertRaisesRegex(ValueError, "Unreviewed change on main at A"):
            require_reviewed_history("repos/owner/repo", "release-C", "C-tree")

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_restore_of_exact_approved_tree_can_release(self, git, api):
        git.side_effect = [f"between\n{APPROVAL_BASE}", "original-tree"]
        api.side_effect = [{"artifacts": []}]
        require_reviewed_history("repos/r", "revert", "original-tree")
        self.assertEqual(api.call_count, 1)

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_reviewed_revert_unblocks_later_merges_after_checkpoint_expiry(
        self, git, api
    ):
        git.side_effect = [
            f"revert\nbetween\n{APPROVAL_BASE}",
            "base-tree",
            "unapproved-tree",
            "base-tree",
        ]
        api.side_effect = [
            {"artifacts": []},
            [[dict(self.pull, merge_commit_sha="between")]],
            [[]],
            [comments()],
            [[dict(self.pull, merge_commit_sha="revert")]],
            [[self.review]],
            {"permission": "write"},
        ]
        require_reviewed_history("repos/owner/repo", "release", "new-tree")
        api.assert_called_with("repos/owner/repo/collaborators/teammate/permission")

    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_rebased_commits_belong_to_their_reviewed_pr(self, git, api):
        git.side_effect = [
            f"tip\nfirst\n{APPROVAL_BASE}",
            "base-tree",
            "first-tree",
            "tip-tree",
        ]
        pull = dict(self.pull, merge_commit_sha="tip")
        api.side_effect = [
            {"artifacts": []},
            [[pull]],
            [[pull]],
            [[self.review]],
            {"permission": "write"},
        ]
        require_reviewed_history("repos/r", "release", "new-tree")
        api.assert_called_with("repos/r/collaborators/teammate/permission")
        with self.assertRaises(ValueError):
            merged_pull_request([pull], "first", {"unrelated"})

    @patch("cloud_release_gate.api", return_value={"object": {"sha": "newer-commit"}})
    @patch("cloud_release_gate.git", return_value="release-commit")
    def test_newer_main_skips_release(self, git, api):
        self.assertFalse(verify("owner/repo", "release-commit"))
        api.assert_called_once_with("repos/owner/repo/git/ref/heads/main")

    @patch("cloud_release_gate.require_reviewed_history")
    @patch("cloud_release_gate.read_proof")
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_exact_tested_tree_can_release(self, git, api, read_proof, history):
        git.side_effect = ["release-commit", "tested-tree"]
        api.side_effect = [
            {"object": {"sha": "release-commit"}},
            [[self.pull]],
            [[self.review]],
            {"permission": "write"},
            {
                "workflow_runs": [
                    {
                        "id": 9,
                        "conclusion": "success",
                        "event": "pull_request",
                        "head_sha": "pr-head",
                    },
                ]
            },
        ]
        read_proof.return_value = self.proof
        self.assertEqual(verify("owner/repo", "release-commit"), self.proof)
        history.assert_called_once_with(
            "repos/owner/repo", "release-commit", "tested-tree"
        )
        read_proof.assert_called_once_with(
            "owner/repo",
            9,
            {"pr": 83, "head": "pr-head", "tree": "tested-tree"},
        )

    @patch("cloud_release_gate.subprocess.run")
    def test_artifact_must_match_tree_and_pr(self, run):
        expected = {"pr": 83, "tree": "tested-tree", "head": "pr-head"}
        proof = {
            **expected,
            "candidate": self.proof["candidate"],
            "images": self.images,
        }

        def download(command, **kwargs):
            artifact = Path(command[-1]) / "tested-merge-tree.json"
            artifact.write_text(json.dumps(proof))
            return Mock(returncode=0)

        run.side_effect = download
        self.assertEqual(read_proof("owner/repo", 9, expected), self.proof)
        self.assertIsNone(
            read_proof("owner/repo", 9, {**expected, "tree": "updated-base-tree"})
        )
        self.assertIsNone(read_proof("owner/repo", 9, {**expected, "pr": 84}))
        proof["candidate"] = "wrong-sha"
        self.assertIsNone(read_proof("owner/repo", 9, expected))
        proof["candidate"] = self.proof["candidate"]
        proof["images"] = {"api": self.images["api"]}
        self.assertIsNone(read_proof("owner/repo", 9, expected))

    @patch("cloud_release_gate.require_reviewed_history")
    @patch("cloud_release_gate.read_proof")
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_old_or_failed_ci_cannot_authorize_release(
        self, git, api, read_proof, history
    ):
        git.side_effect = ["release-commit", "tested-tree"]
        api.side_effect = [
            {"object": {"sha": "release-commit"}},
            [[self.pull]],
            [[self.review]],
            {"permission": "write"},
            {
                "workflow_runs": [
                    {
                        "id": 1,
                        "conclusion": "failure",
                        "event": "pull_request",
                        "head_sha": "pr-head",
                    },
                    {
                        "id": 2,
                        "conclusion": "success",
                        "event": "pull_request",
                        "head_sha": "older-head",
                    },
                    {
                        "id": 3,
                        "conclusion": "success",
                        "event": "pull_request",
                        "head_sha": "pr-head",
                    },
                ]
            },
        ]
        read_proof.return_value = None
        with self.assertRaisesRegex(ValueError, "exact tree"):
            verify("owner/repo", "release-commit")
        read_proof.assert_called_once_with(
            "owner/repo",
            3,
            {"pr": 83, "head": "pr-head", "tree": "tested-tree"},
        )
