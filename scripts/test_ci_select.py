"""Protect the quick/full gate and the cross-container build dependencies."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from ci_select import CHECKS, CONTAINERS, IMAGES, for_event, select


class SelectionTests(unittest.TestCase):
    def parts(self, plan):
        return {row["part"] for row in plan["checks"]}

    def test_frontend_style_edit_runs_the_real_quick_flow(self):
        plan = select(["containers/frontend/src/styles.css"])
        self.assertEqual(self.parts(plan), {"frontend"})
        self.assertEqual(plan["system"], "quick")
        self.assertEqual(plan["arm"], [])

    def test_api_contract_runs_both_sides(self):
        for path in (
            "containers/frontend/openapi.json",
            "containers/api/src/trustmerge_api/review.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.parts(select([path])), {"api", "frontend"})

    def test_job_changes_run_recovery_even_on_drafts(self):
        for path in (
            "containers/worker/src/state.py",
            "containers/api/src/trustmerge_api/jobs/store.py",
            "containers/frontend/src/pages/JobPage.tsx",
            "containers/frontend/e2e/jobs.spec.ts",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path])["system"], "full")

    def test_stage_dependencies_and_image_scopes(self):
        plan = select(["containers/matching/uv.lock"])
        self.assertEqual(self.parts(plan), {"matching", "worker", "ml-workflow"})
        self.assertEqual(set(plan["arm"]), {"matching", "worker"})
        self.assertEqual(set(plan["images"]), {"matching", "worker"})
        self.assertIn(
            "fusion", self.parts(select(["containers/matching/jev_client.py"]))
        )
        ml = select(["containers/ml-workflow/Dockerfile"])
        self.assertEqual(ml["arm"], ["ml-workflow"])
        self.assertEqual(ml["images"], [])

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
            self.assertEqual(select([path]), select([], release=True))
        for event, ref in (
            ("workflow_dispatch", "refs/heads/main"),
            ("push", "refs/heads/milestone4"),
        ):
            plan = for_event(event, {}, ref)
            self.assertEqual(set(plan["arm"]), CONTAINERS)
            self.assertEqual(set(plan["images"]), IMAGES)
            self.assertEqual(self.parts(plan), CHECKS.keys())

    @patch("ci_select.subprocess.run")
    def test_ready_and_later_commits_always_run_every_x64_part(self, diff):
        diff.return_value = subprocess.CompletedProcess(
            [], 0, b"containers/frontend/src/styles.css\0"
        )
        for action in ("opened", "ready_for_review", "synchronize", "reopened"):
            event = {"action": action, "pull_request": {"draft": False}}
            plan = for_event("pull_request", event, "refs/pull/1/merge")
            self.assertEqual(self.parts(plan), CHECKS.keys())
            self.assertEqual(plan["system"], "full")
            self.assertEqual(plan["arm"], [])
        draft = for_event(
            "pull_request", {"pull_request": {"draft": True}}, "refs/pull/1/merge"
        )
        self.assertEqual(draft["system"], "quick")
        self.assertIn("--no-renames", diff.call_args.args[0])
        self.assertIn("HEAD^1", diff.call_args.args[0])

    @patch("ci_select.subprocess.run")
    def test_unavailable_push_base_runs_everything(self, diff):
        diff.return_value = subprocess.CompletedProcess([], 128)
        self.assertEqual(
            for_event("push", {"before": "0" * 40}, "refs/heads/main"),
            select([], release=True),
        )

    def test_all_local_parts_have_a_hosted_check(self):
        script = Path(__file__).with_name("check.sh").read_text()
        parts = next(
            line for line in script.splitlines() if line.startswith("ALL_PARTS=")
        )
        self.assertEqual(set(parts.split('"')[1].split()), CHECKS.keys())
