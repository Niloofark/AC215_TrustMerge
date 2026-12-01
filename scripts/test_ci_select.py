"""Protect the quick/full gate and the cross-container build dependencies."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from ci_select import CHECKS, for_event, select


class SelectionTests(unittest.TestCase):
    def parts(self, plan):
        return {row["part"] for row in plan["checks"]}

    def test_frontend_style_edit_runs_the_real_quick_flow(self):
        plan = select(["containers/frontend/src/styles.css"])
        self.assertEqual(self.parts(plan), {"frontend"})
        self.assertEqual(plan["system"], "quick")

    def test_pulumi_changes_use_the_infrastructure_workflow(self):
        plan = select(["infra/cloud-run/foundation/index.ts", ".github/workflows/pulumi.yml"])
        self.assertEqual(plan["checks"], [])
        self.assertEqual(plan["system"], "none")

    def test_api_contract_runs_both_sides(self):
        for path in (
            "containers/frontend/openapi.json",
            "containers/api/src/trustmerge_api/review.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    self.parts(select([path])),
                    {"api", "frontend"} | (CHECKS.keys() & {"mcp"}),
                )

    def test_job_changes_keep_the_quick_check_during_development(self):
        for path in (
            "containers/worker/src/state.py",
            "containers/api/src/trustmerge_api/jobs/store.py",
            "containers/frontend/src/pages/JobPage.tsx",
            "containers/frontend/e2e/jobs.spec.ts",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path])["system"], "quick")

    def test_stage_dependencies(self):
        plan = select(["containers/matching/uv.lock"])
        self.assertEqual(self.parts(plan), {"matching", "worker", "ml-workflow"})
        self.assertIn(
            "fusion", self.parts(select(["containers/matching/jev_client.py"]))
        )

    def test_docs_shared_changes_and_releases(self):
        self.assertEqual(select(["docs/testing.md"])["checks"], [])
        self.assertEqual(
            self.parts(select(["docs/shared_formats/examples/jobs.json"])),
            CHECKS.keys(),
        )
        self.assertEqual(self.parts(select(["some-new-file"])), CHECKS.keys())
        for path in (
            "docker-compose.yml",
            "scripts/check.sh",
            ".github/actions/build-runtime/action.yml",
        ):
            self.assertEqual(self.parts(select([path])), CHECKS.keys())
            self.assertEqual(select([path])["system"], "quick")

    def test_main_runs_component_checks_and_release_runs_the_full_suite(self):
        main = for_event("push", {}, "refs/heads/main")
        self.assertEqual(self.parts(main), CHECKS.keys())
        self.assertEqual(main["system"], "none")
        for name, ref in (
            ("workflow_dispatch", "refs/heads/my-branch"),
            ("push", "refs/heads/milestone4"),
        ):
            suite = for_event(name, {}, ref)
            self.assertEqual(self.parts(suite), CHECKS.keys())
            self.assertEqual(suite["system"], "full")

    @patch("ci_select.subprocess.run")
    def test_only_ready_for_review_requests_full_pr_validation(self, diff):
        ref = "refs/pull/58/merge"
        ready = for_event("pull_request", {"action": "ready_for_review"}, ref)
        self.assertEqual(self.parts(ready), CHECKS.keys())
        self.assertEqual(ready["system"], "full")
        diff.assert_not_called()

        diff.return_value = subprocess.CompletedProcess(
            [], 0, b"containers/frontend/src/styles.css\0"
        )
        for action in ("opened", "synchronize", "reopened"):
            with self.subTest(action=action):
                update = for_event("pull_request", {"action": action}, ref)
                self.assertEqual(self.parts(update), {"frontend"})
                self.assertEqual(update["system"], "quick")
        self.assertIn("--no-renames", diff.call_args.args[0])
        self.assertIn("HEAD^1", diff.call_args.args[0])

    @patch("ci_select.subprocess.run")
    def test_unavailable_pr_base_runs_all_checks_and_a_quick_system_test(self, diff):
        diff.return_value = subprocess.CompletedProcess([], 128)
        suite = for_event(
            "pull_request", {"action": "synchronize"}, "refs/pull/58/merge"
        )
        self.assertEqual(self.parts(suite), CHECKS.keys())
        self.assertEqual(suite["system"], "quick")

    def test_all_local_parts_have_a_hosted_check(self):
        script = Path(__file__).with_name("check.sh")
        parts = subprocess.check_output(["bash", str(script), "--list"], text=True)
        self.assertEqual(set(parts.split()), CHECKS.keys())

    def test_mcp_draft_changes_select_its_own_suite_when_present(self):
        plan = select(["containers/mcp/src/trustmerge_mcp/server.py"])
        if "mcp" in CHECKS:
            self.assertEqual(self.parts(plan), {"mcp"})
            self.assertEqual(plan["system"], "none")
        else:
            self.assertEqual(self.parts(plan), CHECKS.keys())
