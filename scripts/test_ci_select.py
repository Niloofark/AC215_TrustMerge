"""Protect the unit and pre-merge gates and the cross-container build dependencies."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from ci_select import CHECKS, for_event, select


class SelectionTests(unittest.TestCase):
    def parts(self, plan):
        return {row["part"] for row in plan["runtime"] + plan["components"]}

    def suites(self, plan):
        rows = plan["runtime"] + plan["components"]
        return {row["part"]: row["suite"] for row in rows}

    def test_frontend_style_diff_selects_only_frontend(self):
        plan = select(["containers/frontend/src/styles.css"])
        self.assertEqual(self.parts(plan), {"frontend"})
        self.assertEqual(plan["system"], "none")
        self.assertEqual(
            [row["image"] for row in plan["runtime"]], ["runtime-frontend"]
        )

    def test_cloud_run_pulumi_diff_selects_no_components(self):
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

    def test_diff_selection_for_docs_and_shared_paths(self):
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
        self.assertEqual(self.suites(update), {"frontend": "unit", "api": "full"})
        self.assertEqual(update["system"], "none")
        self.assertEqual(update["component_suite"], "unit")
        self.assertIn("--no-renames", diff.call_args.args[0])
        self.assertIn("HEAD^1", diff.call_args.args[0])

    def test_pre_merge_runs_every_part_full(self):
        ready = for_event("pull_request", "refs/pull/58/merge", pre_merge=True)
        self.assertEqual(self.suites(ready), dict.fromkeys(CHECKS, "full"))

    @patch("ci_select.subprocess.run")
    def test_unavailable_pr_base_runs_all_unit_checks_and_api_full(self, diff):
        diff.return_value = subprocess.CompletedProcess([], 128)
        suite = for_event("pull_request", "refs/pull/58/merge")
        self.assertEqual(
            self.suites(suite), dict.fromkeys(CHECKS, "unit") | {"api": "full"}
        )
        self.assertEqual(suite["system"], "none")
        self.assertEqual(suite["component_suite"], "unit")

    @patch("ci_select.subprocess.run")
    def test_every_pr_update_runs_the_api_integration_tests(self, diff):
        contract = {"frontend": "unit"} | {
            part: "unit" for part in CHECKS.keys() & {"mcp"}
        }
        for paths, expected in (
            ([], {}),
            (["docs/testing.md"], {}),
            (["infra/gke/index.ts", "infra/cloud-run/foundation/index.ts"], {}),
            (["containers/frontend/src/styles.css"], {"frontend": "unit"}),
            (["containers/api/src/trustmerge_api/review.py"], contract),
        ):
            with self.subTest(paths=paths):
                diff.return_value = subprocess.CompletedProcess(
                    [], 0, b"".join(p.encode() + b"\0" for p in paths)
                )
                update = for_event("pull_request", "refs/pull/58/merge")
                self.assertEqual(self.suites(update), expected | {"api": "full"})
                self.assertEqual(update["system"], "none")
                self.assertEqual(update["component_suite"], "unit")

    def test_gke_pulumi_diff_selects_no_components(self):
        plan = select(["infra/gke/index.ts", "infra/gke/Pulumi.yaml"])
        self.assertEqual(plan["runtime"] + plan["components"], [])

    def test_component_workflow_uses_matrix_suite_with_input_fallback(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/component-tests.yml").read_text()
        self.assertIn(
            "SUITE: ${{ matrix.suite || inputs.suite }}",
            [line.strip() for line in workflow.splitlines()],
        )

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
