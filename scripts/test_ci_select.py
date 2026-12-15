"""Protect the unit and pre-merge gates and the cross-container build dependencies."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from ci_select import CHECKS, for_event, select


class SelectionTests(unittest.TestCase):
    def parts(self, plan):
        return {row["part"] for row in plan["runtime"] + plan["components"]}

    def test_frontend_style_edit_runs_frontend_checks_only(self):
        plan = select(["containers/frontend/src/styles.css"])
        self.assertEqual(self.parts(plan), {"frontend"})
        self.assertEqual(plan["system"], "none")
        self.assertEqual(
            [row["image"] for row in plan["runtime"]], ["runtime-frontend"]
        )

    def test_pulumi_changes_use_the_infrastructure_workflow(self):
        plan = select(
            ["infra/cloud-run/foundation/index.ts", ".github/workflows/pulumi.yml"]
        )
        self.assertEqual(plan["runtime"] + plan["components"], [])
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

    def test_job_changes_wait_for_pre_merge_to_run_system_tests(self):
        for path in (
            "containers/worker/src/state.py",
            "containers/api/src/trustmerge_api/jobs/store.py",
            "containers/frontend/src/pages/JobPage.tsx",
            "containers/frontend/e2e/jobs.spec.ts",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path])["system"], "none")

    def test_editing_a_component_test_only_checks_its_owner(self):
        for part in ("api", "matching", "fusion"):
            path = f"containers/{part}/tests/integration/test_example.py"
            with self.subTest(part=part):
                self.assertEqual(self.parts(select([path])), {part})

    def test_stage_dependencies(self):
        plan = select(["containers/matching/uv.lock"])
        self.assertEqual(self.parts(plan), {"matching", "worker", "ml-workflow"})
        self.assertIn(
            "fusion", self.parts(select(["containers/matching/jev_client.py"]))
        )

    def test_docs_shared_changes_and_releases(self):
        self.assertEqual(self.parts(select(["docs/testing.md"])), set())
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
            self.assertEqual(select([path])["system"], "none")

    def test_main_leaves_image_tests_to_pre_merge_and_milestone_runs_full(self):
        main = for_event("push", "refs/heads/main")
        self.assertEqual(self.parts(main), set())
        self.assertEqual(main["runtime"], [])
        self.assertEqual(main["system"], "none")
        self.assertEqual(main["component_suite"], "unit")
        for name, ref in (
            ("workflow_dispatch", "refs/heads/my-branch"),
            ("push", "refs/heads/milestone4"),
        ):
            suite = for_event(name, ref)
            self.assertEqual(self.parts(suite), CHECKS.keys())
            self.assertEqual(suite["system"], "full")
            self.assertEqual(suite["component_suite"], "full")

    @patch("ci_select.subprocess.run")
    def test_pre_merge_can_run_alongside_ordinary_pr_validation(self, diff):
        ref = "refs/pull/58/merge"
        ready = for_event("pull_request", ref, pre_merge=True)
        self.assertEqual(self.parts(ready), CHECKS.keys())
        self.assertEqual(ready["system"], "full")
        self.assertEqual(ready["component_suite"], "full")
        self.assertEqual(
            {row["image"] for row in ready["runtime"]},
            {"runtime-api", "runtime-frontend", "runtime-mcp", "runtime-ms4-worker"},
        )
        self.assertEqual(
            {row["part"] for row in ready["components"]},
            CHECKS.keys() - {"api", "frontend", "mcp", "worker"},
        )
        diff.assert_not_called()

        diff.return_value = subprocess.CompletedProcess(
            [], 0, b"containers/frontend/src/styles.css\0"
        )
        update = for_event("pull_request", ref)
        self.assertEqual(self.parts(update), {"frontend"})
        self.assertEqual(update["system"], "none")
        self.assertEqual(update["component_suite"], "unit")
        self.assertIn("--no-renames", diff.call_args.args[0])
        self.assertIn("HEAD^1", diff.call_args.args[0])

    @patch("ci_select.subprocess.run")
    def test_unavailable_pr_base_runs_all_unit_checks(self, diff):
        diff.return_value = subprocess.CompletedProcess([], 128)
        suite = for_event("pull_request", "refs/pull/58/merge")
        self.assertEqual(self.parts(suite), CHECKS.keys())
        self.assertEqual(suite["system"], "none")

    def test_every_application_pytest_module_has_a_runnable_suite(self):
        containers = Path(__file__).resolve().parents[1] / "containers"
        for part in CHECKS.keys() - {"frontend", "compose"}:
            with self.subTest(part=part):
                project = containers / part
                tests = project / "tests"
                self.assertFalse(list(project.glob("test_*.py")))
                for tier in ("unit", "integration"):
                    self.assertTrue(
                        list((tests / tier).rglob("test_*.py")), f"{part}/{tier}"
                    )
                tiers = (
                    {"unit", "integration", "system"}
                    if part == "api"
                    else {"unit", "integration"}
                )
                for module in tests.rglob("test_*.py"):
                    self.assertIn(
                        module.relative_to(tests).parts[0], tiers, str(module)
                    )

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
