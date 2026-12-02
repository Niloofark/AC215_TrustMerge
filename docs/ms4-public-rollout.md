# Public MS4 rollout plan

On 1 December 2026 (Vancouver), the [public review app](https://trustmerge-app-587577989771.us-central1.run.app) switched to MS4 review mode. Both Cloud Run services in `us-central1` serve commit `91c62c2bc575`. The frontend revision is `trustmerge-app-ms4-91c62c2` and the API revision is `trustmerge-api-ms4-91c62c2`. Each received 100% of its service's traffic. The MCP service was outside this release.

Chromium opened a sample review cell and downloaded a CSV with 39 entity rows through the public URL. All five existing runs were listed. The live browser bundle matched the release image. The public API reported jobs and extraction disabled. The prior revisions are `trustmerge-app-00002-brf` and `trustmerge-api-00006-lkv` if traffic needs to be restored.

Keep the public review link. Give approved demo users a way to submit jobs. Use one synthetic company with Splink matching and tuned fusion for the release check. Live Jev use is approved for [eligible demo data](jev.md#the-data-rule). Check the deployed worker and the provider spending limit before opening the demo.

### Revisions and rollback

The API revision was created on 2 December at 04:32:49 UTC and the frontend at 04:33:03 UTC. Both use images from the `us-central1-docker.pkg.dev/trustmerge/trustmerge` registry.

| Image | Released digest |
|---|---|
| `api` | `sha256:e7db70f05399ab032e5908f218bfcf94a4871ca30fc08951c1094665743b97ce` |
| `frontend` | `sha256:d979d7bb4b345902fb6ae15c23e20a80cf7a780dd47aabdcc64005a7088522da` |

The release used `gcloud run services update` with the image digest, `--no-traffic --tag ms4-review --revision-suffix ms4-91c62c2`, and the existing service settings. The public API leaves `TM_JOBS_ENABLED` and `TM_EXTRACT_ENABLED` unset. Both default to false. The frontend reads the capability flags at runtime. Keep these features off on the public API when connecting a separate signed-in job service.

Keep the `ms4-review` tag on each service for release checks. Its preview URL stays reachable after a traffic change. When rolling back, detach the tag as well to take the failed revision out of public use. Restore both previous revisions if the public review flow breaks. Then open the public site and check the sample run and CSV export.

```bash
gcloud run services update-traffic trustmerge-app --project=trustmerge --region=us-central1 --to-revisions=trustmerge-app-00002-brf=100 --remove-tags=ms4-review
gcloud run services update-traffic trustmerge-api --project=trustmerge --region=us-central1 --to-revisions=trustmerge-api-00006-lkv=100 --remove-tags=ms4-review
```

## Proposed on-demand demo and 30-day cost

The project owner requested an on-demand quote before provisioning. Keep the current public MS4 review link. Limit the new job form to the four Google users with direct project access at rollout. The current form warns that records go to OpenRouter; it cannot identify private data in an upload. For this shared demo, expose Jev only for a server-selected synthetic upload paired with a synthetic benchmark. User-supplied uploads can use local matching and fusion methods. Stop submissions after 30 days and expire demo inputs, job records and results within the agreed retention window. Keep the separate private Pulumi state bucket and its project-owned KMS key for state and recovery.

Use Cloud Run Jobs to start one worker execution per accepted job. Keep the API at zero minimum instances. Reuse the matching and fusion commands. Stage inputs into temporary local storage and publish results to private Cloud Storage only after success. Use Firestore for idempotent submissions, job status and review decisions. Link the protected MS4 app from the existing public review page after a signed-in user has submitted, reviewed and exported a sample. The current Redis/RQ and shared filesystem interfaces need adapters for this design. Applying the existing foundation or workload stack as written would create the always-on design.

**Estimate in USD for 30 days, before credits.** Assume 30 executions averaging 10 billed minutes each, 4 vCPUs and 16 GiB per execution, all in Iowa. A local benchmark completed in 4.3 minutes at about 8 GiB peak. Ten minutes is a planning assumption; verify it on an actual cloud execution before opening access. Count retries in the execution total. [Benchmark](evidence/ms4-throughput/README.md)

| Item | Assumption | Estimated cost |
|---|---|---:|
| Job execution | 18,000 seconds × (4 × $0.000018 + 16 × $0.000002) | $1.87 |
| Demo and state objects | 10 GiB average in regional Standard storage | $0.20 |
| Container images | 10 GB-month of additional stored images | $1.00 |
| State encryption | One active software KMS key version | $0.06 |
| **Priced Google Cloud subtotal** | **30 jobs** | **$3.13** |
| Approved Jev calls | Metered separately by OpenRouter | **Up to the [verified key limit](jev.md#the-limits)** |

At 100 ten-minute executions, compute is $6.24 and the same priced Google Cloud subtotal is $7.50. API requests, database operations, storage operations, secrets, logs, data transfer, build usage and any Gemini extraction calls are additional. Existing MS3 charges and engineering time are outside these figures. A billing alert does not stop spending. Use an application quota, a job timeout and a limit on concurrent jobs. Price observed cold starts, worker RAM and actual model spend in a one-job pilot before raising the quota. [Cloud Run](https://cloud.google.com/run/pricing) · [Storage](https://cloud.google.com/storage/pricing) · [Registry](https://cloud.google.com/artifact-registry/pricing) · [KMS](https://cloud.google.com/kms/pricing) · [Firestore](https://cloud.google.com/firestore/pricing)

### Parallel build map for the on-demand option

| Wave | Part | Owns | Needs first | Proof |
|---|---|---|---|---|
| 0 | Contracts and bootstrap | Job/status schema, demo and state bucket rules, KMS and Pulumi config | Quote accepted | Preview creates no Redis, Filestore or always-on worker; default access is private |
| 1 | Per-job execution | Worker entry point, staging inputs, atomic publication and worker tests | Wave 0 job ID, object paths and state transitions | Run a synthetic company, retry the same ID and verify one published result |
| 1 | API and browser access | API job store, job form, Google sign-in and access tests | Wave 0 job contract and approved account list | Anonymous users cannot submit; a signed-in user can submit once and poll |
| 2 | Join, retention and rollout | Pulumi service wiring, expiry, browser system tests and release evidence | Both wave 1 parts | Signed-in submit/review/export; expiry and rollback tested; public MS4 review remains reachable |

Keep the feature on a rollout branch until the pilot passes. The two wave 1 parts can be built at the same time. Job submission must store a stable ID before dispatch, reconcile an interrupted dispatch, and reject duplicate publication. Keep the four-account list explicit and test that revoking access removes access to job routes.

## Earlier always-on design

The following map describes the original Redis and Filestore option. It is retained for comparison. The on-demand option above is the current proposal. Both designs need the signed-in browser check and a verified rollback to the public MS4 review app. The Redis, Filestore and worker-pool release steps below apply only to the earlier design.

### Parallel build map for the earlier design

Use one feature branch, `feat/ms4-public-rollout`. Each part gets a separate worktree outside the main clone (for example, `../trustmerge-worktrees/<part>`), a branch and a PR to that feature branch. Use its own Compose project for tests. Start commands in the part's worktree, stage files by exact path and leave other worktrees alone. Only the final PR targets `main`. Once the team agrees on access, the cloud backend and web proxy can be built at the same time.

| Wave | Part and goal | Owns | Needs first | Proof |
|---|---|---|---|---|
| 0 | Agree on access, URLs and cost | This plan and the approved release checklist | Project owner chooses the demo users, budget and retention period | Team signs off on the contract below and on a Pulumi cost estimate for Redis, Filestore and the worker |
| 1 | A. Prepare the cloud backend | `infra/cloud-run/foundation/`, `infra/cloud-run/workloads/` and their tests | Wave 0 | Pulumi preview, seed digest check and an authenticated job on the private backend |
| 1 | B. Connect a protected web demo to a private API | New web proxy code and tests under `containers/frontend/`; frontend image and nginx config | Wave 0 | Proxy integration tests with a stub token issuer and a local jobs API; identity checks for anonymous and approved users |
| 2 | Join and release | Web service wiring in `infra/cloud-run/workloads/`, release evidence and README | A and B reviewed on the feature branch | One browser job on a tagged candidate revision, a published run readable in Review, rollback rehearsal and release approval |

#### Contract for A and B

The earlier design kept the existing public review service available during the trial. That service now runs MS4. Put the MS4 demo behind Google identity access for the approved group. All demo users share a workspace, so use approved demo records only. General public uploads would need a separate access and data-retention design.

A exposes the private jobs API origin to B as `API_UPSTREAM`. A grants Cloud Run Invoker to the dedicated web proxy identity alongside the MCP identity. B forwards the browser's same-origin `/api/` calls to that origin and fetches a short-lived Google ID token on the server with the API origin as its audience. The current nginx proxy supplies an API key. The private service needs a valid ID token for Cloud Run IAM. The proxy overwrites incoming credentials, refreshes the token before expiry and fails closed if token acquisition fails. Keep tokens out of browser responses and logs. Test rejection of an anonymous demo request and a direct unauthenticated API request.

#### Release and rollback for the earlier design

1. Record current traffic, revisions and image digests. Inventory the existing runs, model assets and saved review decisions. Verify those needed for the demo can be read from the new storage. Preserve the old deployment and its data.
2. Review the foundation and workload previews with the project owner. After approval, apply through Pulumi, run the seed job and confirm its digest. Enable the worker and jobs API. Check Redis connectivity, shared storage, a fresh worker heartbeat and both default methods in `/api/capabilities`.
3. Test the protected candidate from a browser. Submit one synthetic company, follow the job and open its fused record. Reload and export the run. Check that anonymous visitors cannot submit jobs through the public site. Check that the existing public review link and its sample run still work.
4. Record the commit, image digests, revision names, job ID and run ID. Have the project owner approve the release before changing public navigation or traffic. Link the protected MS4 demo from the public app.
5. If the demo fails, remove the demo link or restore the previous web revision's traffic. Stop admitting new jobs, check queued and running jobs, and retain Redis, the files and both revisions for recovery. Verify the original review page and sample export after rollback.
