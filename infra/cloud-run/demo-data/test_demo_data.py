"""Guard the retention and access rules of the on-demand demo stores."""

import unittest
from pathlib import Path

import yaml


class DemoDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources = yaml.safe_load(Path(__file__).with_name("Pulumi.yaml").read_text())["resources"]

    def test_expiry_covers_late_results_and_abandoned_uploads(self):
        bucket = self.resources["demoBucket"]["properties"]
        self.assertEqual(bucket["publicAccessPrevention"], "enforced")
        self.assertIs(bucket["uniformBucketLevelAccess"], True)
        self.assertIs(bucket["versioning"]["enabled"], False)
        self.assertEqual(bucket["softDeletePolicy"]["retentionDurationSeconds"], 0)
        self.assertIs(bucket["forceDestroy"], False)
        rules = [rule["condition"] for rule in bucket["lifecycleRules"] if rule["action"]["type"] == "Delete"]
        self.assertCountEqual(rules, [{"age": 30}, {"daysSinceCustomTime": 30}])

    def test_every_demo_collection_has_expiry_in_the_dedicated_database(self):
        database = self.resources["demoDatabase"]["properties"]
        self.assertEqual(database["type"], "FIRESTORE_NATIVE")
        self.assertEqual(database["deleteProtectionState"], "DELETE_PROTECTION_ENABLED")
        self.assertEqual(database["name"], "trustmerge-ms4-demo")
        self.assertEqual(database["locationId"], self.resources["demoBucket"]["properties"]["location"])
        fields = [r["properties"] for r in self.resources.values() if r["type"] == "gcp:firestore:Field"]
        self.assertCountEqual([field["collection"] for field in fields], ["jobs", "submissions", "reviews"])
        for field in fields:
            with self.subTest(collection=field["collection"]):
                self.assertEqual(field["database"], "${demoDatabase.name}")
                self.assertEqual(field["field"], "expiresAt")
                self.assertEqual(field["ttlConfig"], {})
