"""Guard the signed-in service, worker job, and least-privilege IAM without cloud access."""

import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).parent
PROGRAM = yaml.safe_load((HERE / "Pulumi.yaml").read_text())
RESOURCES = PROGRAM["resources"]

AUDIENCE = "/projects/587577989771/locations/us-central1/services/trustmerge-ms4-jobs"
DB_CONDITION = 'resource.name == "projects/trustmerge/databases/trustmerge-ms4-demo"'
BUCKET_PREFIX = "projects/_/buckets/trustmerge-ms4-demo-587577989771/objects/jobs/"


class SignedJobsTests(unittest.TestCase):
    """The same style as the demo-data and state stack guards."""

    def _resources_of(self, resource_type):
        return [r for r in RESOURCES.values() if r.get("type") == resource_type]

    def _service(self):
        services = self._resources_of("gcp:cloudrunv2:Service")
        assert len(services) == 1, services
        return services[0]

    def _job(self):
        jobs = self._resources_of("gcp:cloudrunv2:Job")
        assert len(jobs) == 1, jobs
        return jobs[0]

    def test_provider_pins_google_10_5_0_in_trustmerge(self):
        provider = RESOURCES["course"]
        self.assertEqual(provider["options"]["version"], "10.5.0")
        self.assertEqual(provider["properties"]["project"], "trustmerge")
        self.assertEqual(provider["properties"]["region"], "us-central1")

    def test_service_is_native_iap_with_invoker_check_on(self):
        service = self._service()["properties"]
        self.assertEqual(service["name"], "trustmerge-ms4-jobs")
        self.assertEqual(service["project"], "trustmerge")
        self.assertEqual(service["location"], "us-central1")
        self.assertIs(service["deletionProtection"], True)
        self.assertIs(service["invokerIamDisabled"], False)
        self.assertIs(service["iapEnabled"], True)
        scaling = service["template"]["scaling"]
        self.assertEqual(scaling["minInstanceCount"], 0)
        self.assertEqual(scaling["maxInstanceCount"], 2)

    def test_frontend_and_private_sidecar_are_separate_containers(self):
        containers = self._service()["properties"]["template"]["containers"]
        self.assertEqual([c["name"] for c in containers], ["frontend", "api"])
        frontend, api = containers
        self.assertEqual(frontend["ports"]["containerPort"], 80)
        self.assertNotIn("ports", api)
        self.assertEqual(api["startupProbe"]["httpGet"]["port"], 9000)
        self.assertEqual(frontend["dependsOns"], ["api"])
        self.assertEqual(
            frontend["envs"],
            [{"name": "API_UPSTREAM", "value": "http://127.0.0.1:9000"}],
        )

    def test_api_enforces_signed_in_and_demo_boundary(self):
        api = self._service()["properties"]["template"]["containers"][1]
        env = {e["name"]: e["value"] for e in api["envs"]}
        self.assertEqual(env["TM_IAP_REQUIRED"], "true")
        self.assertEqual(env["TM_IAP_AUDIENCE"], AUDIENCE)
        self.assertEqual(
            env["TM_IAP_ALLOWED_EMAILS"],
            "${iapEmail1},${iapEmail2},${iapEmail3},${iapEmail4}",
        )
        self.assertEqual(
            env["TM_CLOUD_TRUSTED_ORIGINS"],
            "https://trustmerge-ms4-jobs-587577989771.us-central1.run.app",
        )
        self.assertEqual(env["TM_JOBS_ENABLED"], "true")
        self.assertEqual(env["TM_EXTRACT_ENABLED"], "false")
        self.assertEqual(env["TM_CLOUD_PROJECT"], "trustmerge")
        self.assertEqual(env["TM_CLOUD_DATABASE"], "trustmerge-ms4-demo")
        self.assertEqual(env["TM_CLOUD_BUCKET"], "trustmerge-ms4-demo-587577989771")
        self.assertEqual(
            env["TM_CLOUD_JOB_NAME"],
            "projects/trustmerge/locations/us-central1/jobs/trustmerge-ms4-worker",
        )
        self.assertEqual(env["TM_CLOUD_MAX_EXECUTIONS"], "30")
        self.assertEqual(env["TM_DEMO_ENDS_AT"], "${demoEndsAt}")

    def test_worker_job_is_single_task_run_cloud_no_retries(self):
        job = self._job()["properties"]
        self.assertEqual(job["name"], "trustmerge-ms4-worker")
        self.assertIs(job["deletionProtection"], True)
        template = job["template"]
        self.assertEqual(template["taskCount"], 1)
        self.assertEqual(template["parallelism"], 1)
        self.assertEqual(template["template"]["maxRetries"], 0)
        self.assertEqual(template["template"]["timeout"], "600s")
        container = template["template"]["containers"][0]
        self.assertEqual(container["commands"], ["tm-worker"])
        self.assertEqual(container["args"], ["run-cloud"])
        self.assertEqual(
            container["resources"]["limits"], {"cpu": "4", "memory": "16Gi"}
        )

    def test_worker_takes_job_id_only_at_dispatch(self):
        env = {
            e["name"]: e["value"]
            for e in self._job()["properties"]["template"]["template"]["containers"][0][
                "envs"
            ]
        }
        self.assertNotIn("TM_CLOUD_JOB_ID", env)
        self.assertEqual(env["TM_CLOUD_PROJECT"], "trustmerge")
        self.assertEqual(env["TM_CLOUD_DATABASE"], "trustmerge-ms4-demo")
        self.assertEqual(env["TM_CLOUD_BUCKET"], "trustmerge-ms4-demo-587577989771")
        self.assertEqual(env["TM_DEMO_ENDS_AT"], "${demoEndsAt}")

    def test_worker_uses_the_benchmark_subset(self):
        env = {
            e["name"]: e["value"]
            for e in self._job()["properties"]["template"]["template"]["containers"][0][
                "envs"
            ]
        }
        self.assertEqual(env["TM_BENCH"], "/data/raw/madi")
        self.assertEqual(env["TM_BASELINE_DATA_DIR"], "/fixtures/baseline_small/data")
        self.assertEqual(
            env["TM_BASELINE_MAPPING"], "/fixtures/baseline_small/schema_mapping.csv"
        )

    def test_exactly_two_new_service_accounts(self):
        accounts = self._resources_of("gcp:serviceaccount:Account")
        self.assertEqual(
            sorted(a["properties"]["accountId"] for a in accounts),
            ["trustmerge-ms4-jobs", "trustmerge-ms4-worker"],
        )

    def test_images_are_config_driven_not_hardcoded(self):
        containers = self._service()["properties"]["template"]["containers"]
        job_container = self._job()["properties"]["template"]["template"]["containers"][
            0
        ]
        images = [
            containers[0]["image"],
            containers[1]["image"],
            job_container["image"],
        ]
        self.assertEqual(
            images,
            [
                f"us-central1-docker.pkg.dev/trustmerge/trustmerge/{name}@sha256:${{{key}Digest}}"
                for name, key in (
                    ("frontend", "frontend"),
                    ("api", "api"),
                    ("ms4-worker", "worker"),
                )
            ],
        )

    def test_firestore_access_is_both_accounts_on_named_database_only(self):
        grants = self._resources_of("gcp:projects:IAMMember")
        members = sorted(g["properties"]["member"] for g in grants)
        self.assertEqual(
            members,
            [
                "serviceAccount:${webServiceAccount.email}",
                "serviceAccount:${workerServiceAccount.email}",
            ],
        )
        for grant in grants:
            with self.subTest(member=grant["properties"]["member"]):
                self.assertEqual(grant["properties"]["role"], "roles/datastore.user")
                self.assertEqual(
                    grant["properties"]["condition"]["expression"],
                    DB_CONDITION + ' && request.time < timestamp("${demoEndsAt}")',
                )

    def test_gcs_grants_match_the_worker_and_api_operations(self):
        inputs = ("/input/spec.json", "/input/upload.csv")
        outputs = (
            "/fused.csv",
            "/candidates.csv",
            "/run.json",
            "/membership.csv",
            "/metrics.json",
            "/tuned_rules.json",
            "/manifest.json",
        )
        expected = {
            "webBucketReader": ("webServiceAccount", "objectViewer", (), False),
            "webBucketCreator": ("webServiceAccount", "objectCreator", inputs, False),
            "workerBucketReader": (
                "workerServiceAccount",
                "objectViewer",
                inputs,
                False,
            ),
            "workerBucketCreator": (
                "workerServiceAccount",
                "objectCreator",
                outputs,
                True,
            ),
        }
        self.assertEqual(
            len(self._resources_of("gcp:storage:BucketIAMMember")), len(expected)
        )
        for resource, (account, role, suffixes, attempts_only) in expected.items():
            with self.subTest(resource=resource):
                grant = RESOURCES[resource]["properties"]
                self.assertEqual(grant["bucket"], "trustmerge-ms4-demo-587577989771")
                self.assertEqual(
                    grant["member"], f"serviceAccount:${{{account}.email}}"
                )
                self.assertEqual(grant["role"], "roles/storage." + role)
                checks = [f'resource.name.startsWith("{BUCKET_PREFIX}")']
                if attempts_only:
                    checks.append('resource.name.extract("/objects/jobs/{job}/") != ""')
                    checks.append(
                        'resource.name.extract("/objects/jobs/{job}/") == resource.name.extract("/objects/jobs/{job}/attempts/")'
                    )
                    checks.append('resource.name.extract("/attempts/{attempt}/") != ""')
                if suffixes:
                    checks.append(
                        "("
                        + " || ".join(
                            f'resource.name.endsWith("{name}")' for name in suffixes
                        )
                        + ")"
                    )
                checks.append('request.time < timestamp("${demoEndsAt}")')
                self.assertEqual(grant["condition"]["expression"], " && ".join(checks))

    def test_dispatch_grant_is_web_account_on_this_job_only(self):
        grants = self._resources_of("gcp:cloudrunv2:JobIamMember")
        self.assertEqual(len(grants), 1)
        grant = grants[0]["properties"]
        self.assertEqual(grant["role"], "roles/run.jobsExecutorWithOverrides")
        self.assertEqual(grant["member"], "serviceAccount:${webServiceAccount.email}")
        self.assertEqual(grant["name"], "${workerJob.name}")

    def test_iap_service_agent_invokes_only_this_service(self):
        grants = self._resources_of("gcp:cloudrunv2:ServiceIamMember")
        self.assertEqual(len(grants), 1)
        grant = grants[0]["properties"]
        self.assertEqual(grant["role"], "roles/run.invoker")
        self.assertEqual(grant["member"], "serviceAccount:${iapIdentity.email}")
        self.assertEqual(grant["name"], "${webService.name}")

    def test_four_users_get_https_access_with_expiry(self):
        grants = self._resources_of("gcp:iap:WebCloudRunServiceIamMember")
        self.assertEqual(
            sorted(g["properties"]["member"] for g in grants),
            [
                "user:${iapEmail1}",
                "user:${iapEmail2}",
                "user:${iapEmail3}",
                "user:${iapEmail4}",
            ],
        )
        for grant in grants:
            with self.subTest(member=grant["properties"]["member"]):
                self.assertEqual(
                    grant["properties"]["cloudRunServiceName"], "${webService.name}"
                )
                self.assertEqual(grant["properties"]["location"], "us-central1")
                self.assertEqual(
                    grant["properties"]["role"], "roles/iap.httpsResourceAccessor"
                )
                self.assertEqual(
                    grant["properties"]["condition"]["expression"],
                    'request.time < timestamp("${demoEndsAt}")',
                )

    def test_no_admin_or_public_grants_anywhere(self):
        for name, resource in RESOURCES.items():
            if not isinstance(resource, dict):
                continue
            role = resource.get("properties", {}).get("role", "")
            self.assertNotIn(
                role,
                (
                    "roles/owner",
                    "roles/editor",
                    "roles/viewer",
                    "roles/resourcemanager.projectIamAdmin",
                ),
            )
            member = resource.get("properties", {}).get("member", "")
            self.assertNotIn(member, ("allUsers", "allAuthenticatedUsers"))


if __name__ == "__main__":
    unittest.main()
