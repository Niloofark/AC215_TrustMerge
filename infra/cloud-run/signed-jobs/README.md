# Signed-in MS4 jobs on Cloud Run

The existing public site serves review. This stack adds a second site at
`https://trustmerge-ms4-jobs-587577989771.us-central1.run.app`.
Google Identity-Aware Proxy (IAP) checks sign-in. Four named users can enter.
The API also checks the signed assertion and its audience. The browser reaches nginx on port 80.
Nginx forwards API requests to the sidecar on port 9000. Use the numbered URL above
for all submissions. The browser origin check accepts that URL only.

The web service scales to zero. Each accepted upload can start one Cloud Run execution
of `trustmerge-ms4-worker` (4 vCPUs, 16 GiB, 600 seconds, zero automatic retries).
The API reserves each dispatch against the same 30-execution budget. Users can upload
a CSV or enter one company. Matching uses Splink and fusion uses tuned rules.

## Prepare the release

1. Use reviewed release images containing the [submission API](https://github.com/Niloofark/AC215_TrustMerge/pull/76)
   and [cloud worker](https://github.com/Niloofark/AC215_TrustMerge/pull/75). Run
   `worker-image/build.sh <reviewed-commit>` to build the worker with the small demo benchmark.
   Push the release images to the TrustMerge Artifact Registry as `frontend`, `api` and `ms4-worker`.
2. Use the [TrustMerge state backend](../state/README.md) and its KMS key for the production stack.
   Set `frontendDigest`, `apiDigest` and `workerDigest` to the 64 hex characters after `sha256:`
   in the three published digests. Set `demoEndsAt` to the original approved UTC deadline,
   `2027-01-01T03:59:39Z`. Store the four distinct approved email addresses in `iapEmail1`
   through `iapEmail4` using `pulumi config set --secret`. Keep production config outside Git.
3. The project owner sets up an **External** OAuth consent screen for the two personal Google
   accounts. If the app is in testing, register the approved accounts as test users. For this
   Cloud Run service, open **Security → Edit policy → Configure in IAP**, generate the OAuth
   credentials and save. [Google's outside-organization setup](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run#outside_org)
4. Run `python3 -m unittest discover -s infra/cloud-run/signed-jobs` from the repo root.
   Run `pulumi preview --stack production` here. Check both service identities, four service-scoped
   IAP user grants, and the expiry on data access. The IAP service agent invokes the web service.
   Only the web account gets permission to start this worker with a job ID override.
5. Release after human merge review. In the signed-in browser, submit one synthetic company,
   open its fused record, reload and export it. Check expired and unauthorized jobs are hidden.
   Verify the five public review runs and CSV export before adding the signed-in link there.

## Dispatch permissions

Cloud Run requires `run.jobs.runWithOverrides` to pass the job ID. Google grants it
for the whole worker job. A caller with this permission can also override the task count,
arguments, environment variables or timeout. The API builds its own override with one task and one job ID.
The identity has no dispatch grant on another job. A stolen service credential could
bypass the application budget. The project owner can monitor that risk with a Cloud
Billing budget alert. An alert reports spending and does not enforce a cap.

Build the worker image from the reviewed commit that contains the merged worker
and infrastructure changes. The same commit must provide the worker sources
and its build script. At teardown, remove the service-specific IAP client in
the Cloud console if this demo was its only user. Keep any client shared by
another service. Keep the project-wide branding and encrypted Pulumi state.
