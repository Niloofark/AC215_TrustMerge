import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cloud_release_gate import read_proof, merged_pull_request, require_approval, verify


class ReleaseGateTests(unittest.TestCase):
    images = {
        name: "sha256:" + char * 64
        for name, char in zip(
            ("api", "frontend", "mcp", "ms4-worker"), "abcd", strict=True
        )
    }
    proof = {"run": 9, "candidate": "a" * 40, "images": images}

    def setUp(self):
        self.pull = {
            "number": 83,
            "user": {"id": 100},
            "base": {"ref": "main"},
            "head": {"sha": "pr-head"},
            "merged_at": "2026-12-02T20:00:00Z",
            "merge_commit_sha": "release-commit",
        }

    review = {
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
    def test_paginated_review_replaced_by_approval_then_comment(self, api):
        api.side_effect = [
            [[dict(self.review, state="CHANGES_REQUESTED")],
             [self.review, dict(self.review, state="COMMENTED")]],
            {"permission": "write"},
        ]
        require_approval("repos/owner/repo", self.pull)
        api.assert_any_call("repos/owner/repo/pulls/83/reviews", "--paginate", "--slurp")
        api.assert_called_with("repos/owner/repo/collaborators/teammate/permission")

    def test_release_requires_the_actual_main_merge(self):
        self.assertEqual(merged_pull_request([self.pull], "release-commit"), self.pull)
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request([self.pull], "direct-push")
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request(
                [{**self.pull, "base": {"ref": "staging"}}], "release-commit"
            )

    @patch("cloud_release_gate.api", return_value={"object": {"sha": "newer-commit"}})
    @patch("cloud_release_gate.git", return_value="release-commit")
    def test_newer_main_skips_release(self, git, api):
        self.assertFalse(verify("owner/repo", "release-commit"))
        api.assert_called_once_with("repos/owner/repo/git/ref/heads/main")

    @patch("cloud_release_gate.read_proof")
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_exact_tested_tree_can_release(self, git, api, read_proof):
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

    @patch("cloud_release_gate.read_proof")
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_old_or_failed_ci_cannot_authorize_release(self, git, api, read_proof):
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
