import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cloud_release_gate import artifact_matches, merged_pull_request, verify


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.pull = {
            "number": 83,
            "base": {"ref": "main"},
            "head": {"sha": "pr-head"},
            "merged_at": "2026-12-02T20:00:00Z",
            "merge_commit_sha": "release-commit",
        }

    def test_release_requires_the_actual_main_merge(self):
        self.assertEqual(merged_pull_request([self.pull], "release-commit"), self.pull)
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request([self.pull], "direct-push")
        with self.assertRaisesRegex(ValueError, "PR merged into main"):
            merged_pull_request([{**self.pull, "base": {"ref": "staging"}}], "release-commit")

    @patch("cloud_release_gate.api", return_value={"object": {"sha": "newer-commit"}})
    @patch("cloud_release_gate.git", return_value="release-commit")
    def test_newer_main_skips_release(self, git, api):
        self.assertFalse(verify("owner/repo", "release-commit"))
        api.assert_called_once_with("repos/owner/repo/git/ref/heads/main")

    @patch("cloud_release_gate.artifact_matches", return_value=True)
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_exact_tested_tree_can_release(self, git, api, artifact_matches):
        git.side_effect = ["release-commit", "tested-tree"]
        api.side_effect = [
            {"object": {"sha": "release-commit"}},
            [[self.pull]],
            {"workflow_runs": [
                {"id": 9, "conclusion": "success", "event": "pull_request", "head_sha": "pr-head"},
            ]},
        ]
        self.assertTrue(verify("owner/repo", "release-commit"))
        artifact_matches.assert_called_once_with(
            "owner/repo", 9, {"pr": 83, "head": "pr-head", "tree": "tested-tree"},
        )

    @patch("cloud_release_gate.subprocess.run")
    def test_artifact_must_match_tree_and_pr(self, run):
        proof = {"pr": 83, "tree": "tested-tree", "head": "pr-head"}

        def download(command, **kwargs):
            artifact = Path(command[-1]) / "tested-merge-tree.json"
            artifact.write_text(json.dumps(proof))
            return Mock(returncode=0)

        run.side_effect = download
        self.assertTrue(artifact_matches("owner/repo", 9, proof))
        self.assertFalse(artifact_matches("owner/repo", 9, {**proof, "tree": "updated-base-tree"}))
        self.assertFalse(artifact_matches("owner/repo", 9, {**proof, "pr": 84}))

    @patch("cloud_release_gate.artifact_matches")
    @patch("cloud_release_gate.api")
    @patch("cloud_release_gate.git")
    def test_old_or_failed_ci_cannot_authorize_release(self, git, api, artifact_matches):
        git.side_effect = ["release-commit", "tested-tree"]
        api.side_effect = [
            {"object": {"sha": "release-commit"}},
            [[self.pull]],
            {"workflow_runs": [
                {"id": 1, "conclusion": "failure", "event": "pull_request", "head_sha": "pr-head"},
                {"id": 2, "conclusion": "success", "event": "pull_request", "head_sha": "older-head"},
                {"id": 3, "conclusion": "success", "event": "pull_request", "head_sha": "pr-head"},
            ]},
        ]
        artifact_matches.return_value = False
        with self.assertRaisesRegex(ValueError, "exact tree"):
            verify("owner/repo", "release-commit")
        artifact_matches.assert_called_once_with(
            "owner/repo", 3, {"pr": 83, "head": "pr-head", "tree": "tested-tree"},
        )
