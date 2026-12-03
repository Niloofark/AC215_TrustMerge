# Public MS4 jobs on Cloud Run

The public review site links to the job form after the release check. The form
accepts one company or a CSV. When Jev is configured, eligible forms select it
for both matching and fusion. Users can select Splink or tuned rules. The
browser stores a secure cookie so the same browser can reopen its job, review
its records and export a CSV. Job data stays in the private demo bucket and the
named Firestore database. Each job expires 30 days after submission.

This stack creates `trustmerge-ms4-jobs` and `trustmerge-ms4-worker`. Nginx serves
the form and forwards API calls to its sidecar over port 9000. The browser service
scales to zero. Each worker execution has one task with 4 vCPUs, 16 GiB, a ten-minute
timeout and zero Cloud Run retries. The API limits the total accepted jobs and paid
or unconfirmed dispatches to 30 each. All visitors share that budget. Jobs are
accepted in order until it runs out. The sample runs and their shared review
logs are available on the original review site.

## Prepare the release

1. Build the API, frontend and worker from the reviewed rollout commit. Run
   `worker-image/build.sh <commit>` for the worker with the small benchmark.
   Push the images as `frontend`, `api` and `ms4-worker` to the TrustMerge Artifact Registry.
2. Use the [private Pulumi backend](../state/README.md). Set `frontendDigest`,
   `apiDigest` and `workerDigest` to the hex parts of the published digests.
   Set `demoEndsAt` to `2027-01-01T03:59:39Z` and `resultAccessEndsAt` to
   `2027-01-31T03:59:39Z`. The latter gives the last job its full retention period.
3. From the repo root, run `python3 -m unittest discover -s infra/cloud-run/public-jobs`.
   From this directory, run `pulumi preview --stack production`. Check that only
   the web service can have its invoker check turned off. Both runtime accounts
   have access scoped to the named demo data. Only the web account can dispatch
   this worker. Keep the original public review services out of this stack.
4. After human merge review, set `publicAccess=true`, preview and apply. Open
   https://trustmerge-ms4-jobs-587577989771.us-central1.run.app/jobs/new
   in a clean browser. Submit one synthetic company. Open its run, save a review
   decision, reload and export it. In a second browser, verify the job and every
   result route return 404. Use the numbered URL for all submissions.
5. Set `TM_JOB_FORM_URL` on the public review API to the verified URL. Deploy the
   matching frontend build. Check the Submit a job link and a sample CSV export.

Cloud Run grants `run.jobs.runWithOverrides` for the worker job. The API uses it
to set the job ID and start one task within the quoted limit. Protect the runtime
identity because this role also permits argument, environment and timeout overrides.

## Make the Jev demo available

The stack creates the empty `trustmerge-ms4-jev` secret. Check the approved
OpenRouter key limit, then add the key as a version in Secret Manager. Set
`jevSecretVersion` to that version number and apply the reviewed stack. Use a
number, such as `1`. The worker reads the key when either stage uses Jev.
On the job service, check that `/api/capabilities` reports both
`matching.jev.available` and `fusion.jev.available`. Open **One company**
and submit a company from the packaged benchmark, such as Microsoft. Open its
run and verify that both stages used Jev. This check spends one job.

Public Jev jobs use the shared 30-execution quota and a US$0.25 per-run budget.
Typed companies and eligible CSVs use the small MaDI-Bench dataset packed into the
worker. The optional **Jev demo** uses a separate fictional company and benchmark.

## Rollback

Clear `jevSecretVersion` and apply to close Jev submissions. Let active Jev jobs
finish, then disable the Secret Manager version. Do the same at the end of the
demo. The worker's read grant also expires at `demoEndsAt`.

Clear `TM_JOB_FORM_URL` on the review API. If submissions need to close at once,
set `publicAccess=false` and apply the stack. Keep the data and encrypted deployment
state. Verify that the sample reviews and exports on the public review site still open.
