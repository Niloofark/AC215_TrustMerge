"""Check the production state boundary without cloud credentials."""

import unittest
from pathlib import Path

import yaml


class StateStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = yaml.safe_load(Path(__file__).with_name("Pulumi.yaml").read_text())
        cls.resources = cls.program["resources"]

    def test_state_bucket_is_private_versioned_and_encrypted(self):
        bucket = self.resources["stateBucket"]
        properties = bucket["properties"]
        self.assertEqual(properties["project"], "trustmerge")
        self.assertEqual(properties["location"], "us-central1")
        self.assertEqual(self.resources["keyRing"]["properties"]["location"], properties["location"])
        self.assertEqual(properties["publicAccessPrevention"], "enforced")
        self.assertIs(properties["uniformBucketLevelAccess"], True)
        self.assertIs(properties["forceDestroy"], False)
        self.assertIs(properties["versioning"]["enabled"], True)
        self.assertEqual(properties["encryption"]["defaultKmsKeyName"], "${stateKey.id}")
        self.assertIn("${storageKeyAccess}", bucket["options"]["dependsOn"])

    def test_storage_agent_grant_is_scoped_to_the_project_key(self):
        grant = self.resources["storageKeyAccess"]
        self.assertEqual(grant["type"], "gcp:kms:CryptoKeyIAMMember")
        self.assertEqual(grant["properties"], {
            "cryptoKeyId": "${stateKey.id}",
            "role": "roles/cloudkms.cryptoKeyEncrypterDecrypter",
            "member": "serviceAccount:service-587577989771@gs-project-accounts.iam.gserviceaccount.com",
        })
        self.assertEqual(self.resources["keyRing"]["properties"]["project"], "trustmerge")
        self.assertEqual(self.program["outputs"]["secretsProvider"], "gcpkms://${stateKey.id}")
        for name in ("stateBucket", "stateKey", "keyRing", "storageKeyAccess"):
            with self.subTest(resource=name):
                self.assertIs(self.resources[name]["options"]["protect"], True)
