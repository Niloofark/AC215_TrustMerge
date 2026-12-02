"""Check pilot spend limits and the exact destination of its write grant."""

import unittest
from pathlib import Path

import yaml


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources = yaml.safe_load(Path(__file__).with_name("Pulumi.yaml").read_text())["resources"]

    def test_one_task_with_pinned_image_and_timeout(self):
        execution = self.resources["pilot"]["properties"]["template"]
        self.assertEqual(execution["taskCount"], 1)
        self.assertEqual(execution["parallelism"], 1)
        task = execution["template"]
        self.assertEqual((task["maxRetries"], task["timeout"]), (0, "600s"))
        self.assertEqual(task["serviceAccount"], "${identity.email}")
        container, = task["containers"]
        self.assertEqual(container["resources"]["limits"], {"cpu": "4", "memory": "16Gi"})
        self.assertEqual(container["image"], "us-central1-docker.pkg.dev/trustmerge/trustmerge/ms4-pilot@sha256:${imageDigest}")

    def test_identity_can_only_create_the_one_export_before_close(self):
        grant = self.resources["exportGrant"]["properties"]
        self.assertEqual(grant["role"], "roles/storage.objectCreator")
        self.assertEqual(grant["member"], "serviceAccount:${identity.email}")
        bucket = grant["bucket"]
        self.assertEqual(bucket, "trustmerge-ms4-demo-587577989771")
        self.assertEqual(grant["condition"]["expression"],
                         f'resource.name == "projects/_/buckets/{bucket}/objects/jobs/${{jobId}}/attempts/pilot/export.zip" '
                         '&& request.time < timestamp("${endsAt}")')
