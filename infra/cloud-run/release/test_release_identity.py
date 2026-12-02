import unittest
from pathlib import Path

import yaml


class ReleaseIdentityTests(unittest.TestCase):
    def setUp(self):
        program = Path(__file__).with_name("Pulumi.yaml")
        self.resources = yaml.safe_load(program.read_text())["resources"]

    def test_only_the_production_release_workflow_can_get_credentials(self):
        provider = self.resources["provider"]["properties"]
        self.assertEqual(provider["oidc"]["issuerUri"], "https://token.actions.githubusercontent.com")
        self.assertCountEqual(
            provider["attributeCondition"].split(" && "),
            [
                "assertion.repository_id == '1404811636'",
                "assertion.repository_owner_id == '77537441'",
                "assertion.ref == 'refs/heads/main'",
                "assertion.event_name == 'workflow_run'",
                "assertion.workflow_ref == 'Niloofark/AC215_TrustMerge/.github/workflows/cloud-run-release.yml@refs/heads/main'",
            ],
        )

    def test_state_writes_are_limited_to_public_jobs_production(self):
        paths = "projects/_/buckets/trustmerge-pulumi-state-587577989771/objects/.pulumi"
        stack_path = "trustmerge-ms4-public-jobs/production"
        checkpoint = f"{paths}/stacks/{stack_path}.json"
        # The DIY backend uses a fully qualified stack name for locks.
        prefixes = [
            f"{paths}/history/{stack_path}/",
            f"{paths}/backups/{stack_path}/",
            f"{paths}/locks/organization/{stack_path}/",
        ]
        expected = [f"resource.name == '{checkpoint}'", f"resource.name == '{checkpoint}.bak'"]
        expected.extend(f"resource.name.startsWith('{prefix}')" for prefix in prefixes)
        condition = self.resources["stateObjects"]["properties"]["condition"]["expression"]
        self.assertCountEqual(condition.split(" || "), expected)
