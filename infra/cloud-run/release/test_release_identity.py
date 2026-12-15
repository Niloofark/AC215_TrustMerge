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

    def assert_state_writes_limited_to(self, resource, project):
        paths = "projects/_/buckets/trustmerge-pulumi-state-587577989771/objects/.pulumi"
        stack_path = f"{project}/production"
        checkpoint = f"{paths}/stacks/{stack_path}.json"
        # The DIY backend uses a fully qualified stack name for locks.
        prefixes = [
            f"{paths}/history/{stack_path}/",
            f"{paths}/backups/{stack_path}/",
            f"{paths}/locks/organization/{stack_path}/",
        ]
        expected = [f"resource.name == '{checkpoint}'", f"resource.name == '{checkpoint}.bak'"]
        expected.extend(f"resource.name.startsWith('{prefix}')" for prefix in prefixes)
        properties = self.resources[resource]["properties"]
        self.assertEqual(properties["role"], "roles/storage.objectAdmin")
        self.assertCountEqual(properties["condition"]["expression"].split(" || "), expected)

    def test_state_writes_are_limited_to_public_jobs_production(self):
        self.assert_state_writes_limited_to("stateObjects", "trustmerge-ms4-public-jobs")

    def test_state_writes_are_limited_to_gke_apps_production(self):
        self.assert_state_writes_limited_to("appsStateObjects", "trustmerge-gke-apps")

    def test_no_access_to_the_cluster_stack_state(self):
        for name, resource in self.resources.items():
            condition = resource.get("properties", {}).get("condition", {}).get("expression", "")
            self.assertNotIn("trustmerge-gke-cluster", condition, name)

    def test_release_can_view_the_cluster(self):
        viewer = self.resources["clusterViewer"]
        self.assertEqual(viewer["type"], "gcp:projects:IAMMember")
        self.assertEqual(viewer["properties"]["role"], "roles/container.clusterViewer")
        self.assertEqual(viewer["properties"]["member"], "serviceAccount:${releaseAccount.email}")
