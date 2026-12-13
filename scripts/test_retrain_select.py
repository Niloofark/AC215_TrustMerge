"""Which pushes to main retrain the confidence model, and the workflow that acts on it."""

import re
import unittest
from pathlib import Path
from unittest.mock import patch

from retrain_select import for_event, select

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "retrain.yml"


class SelectionTests(unittest.TestCase):
    def test_pipeline_code_retrains(self):
        for path in (
            "containers/fusion/src/fusion_engine/train.py",
            "containers/matching/cli.py",
            "containers/ingestion/cli.py",
            "containers/ml-workflow/cli.py",
            "containers/fusion/pyproject.toml",
            "containers/matching/Dockerfile",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path]), {"retrain": True, "bench": False, "reasons": [path]})

    def test_benchmark_inputs_retrain_and_are_uploaded_first(self):
        for path in (
            "data/raw/madi/use cases/companies/base/input/data/forbes.csv",
            "data/normalized/schema_mapping.csv",
        ):
            with self.subTest(path=path):
                self.assertEqual(select([path]), {"retrain": True, "bench": True, "reasons": [path]})

    def test_tests_docs_other_parts_and_dvc_outputs_do_not_retrain(self):
        self.assertFalse(
            select(
                [
                    "containers/fusion/tests/unit/test_train.py",
                    "containers/matching/README.md",
                    "containers/api/src/trustmerge_api/main.py",
                    "containers/worker/src/tm_worker/settings.py",
                    "containers/frontend/src/App.tsx",
                    "data/runs.dvc",
                    "data/matching.dvc",
                    "data/normalized/forbes.csv",
                    "README.md",
                    "docs/testing.md",
                    ".github/workflows/retrain.yml",
                ]
            )["retrain"]
        )

    def test_reasons_are_sorted_and_only_the_triggers(self):
        selection = select(["docs/x.md", "containers/matching/cli.py", "containers/fusion/src/a.py"])
        self.assertEqual(selection["reasons"], ["containers/fusion/src/a.py", "containers/matching/cli.py"])

    def test_a_manual_run_always_retrains(self):
        self.assertEqual(
            for_event("workflow_dispatch", upload_bench=True),
            {"retrain": True, "bench": True, "reasons": ["started by hand"]},
        )

    def test_a_push_without_its_parent_retrains_nothing(self):
        failed = type("Result", (), {"returncode": 128, "stdout": b""})()
        with patch("retrain_select.subprocess.run", return_value=failed):
            self.assertFalse(for_event("push")["retrain"])

    def test_a_push_reads_the_files_of_its_own_commit(self):
        changed = type("Result", (), {"returncode": 0, "stdout": b"containers/fusion/src/a.py\0README.md\0"})()
        with patch("retrain_select.subprocess.run", return_value=changed) as run:
            self.assertTrue(for_event("push")["retrain"])
        self.assertEqual(run.call_args.args[0][-3:], ["HEAD^1", "HEAD", "--"])


class WorkflowTests(unittest.TestCase):
    """Plain-text checks, so they need nothing beyond the standard library on the runner."""

    text = WORKFLOW.read_text(encoding="utf-8")

    def test_runs_on_pushes_to_main_and_by_hand(self):
        self.assertRegex(self.text, r"(?m)^  push:\n    branches: \[main\]$")
        self.assertRegex(self.text, r"(?m)^  workflow_dispatch:$")

    def test_retrains_one_at_a_time_without_cancelling_a_running_pipeline(self):
        self.assertIn("group: retrain-confidence-model", self.text)
        self.assertIn("cancel-in-progress: false", self.text)

    def test_signs_in_with_workload_identity_not_a_key(self):
        self.assertIn("vars.TRUSTMERGE_RETRAIN_WIF_PROVIDER", self.text)
        self.assertIn("vars.TRUSTMERGE_RETRAIN_SA", self.text)
        self.assertIn("id-token: write", self.text)
        self.assertNotRegex(self.text, r"credentials_json|secrets\.GOOGLE")

    def test_the_pipeline_parts_are_tested_before_anything_is_built_or_trained(self):
        self.assertRegex(self.text, r"needs: \[select, ci\]")
        self.assertIn("scripts/check.sh --suite full", self.text)
        for part in ("ingestion", "matching", "fusion", "ml-workflow"):
            self.assertRegex(self.text, rf"part: \[[^\]]*\b{re.escape(part)}\b")

    def test_retrains_through_deploy_sh(self):
        for command in ("scripts/deploy.sh pipelines", "scripts/deploy.sh train", "scripts/deploy.sh bench"):
            self.assertIn(command, self.text)


if __name__ == "__main__":
    unittest.main()
