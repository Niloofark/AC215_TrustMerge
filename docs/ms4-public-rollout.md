# Public MS4 rollout plan

On 1 December 2026, the course project's Cloud Run service list in `us-central1` showed `trustmerge-app`, `trustmerge-api` and `trustmerge-mcp-staging`. The public app served MS3. Its `/api/capabilities` route returned 404. The [Pulumi workload project](../infra/cloud-run/workloads/README.md) defines a separate private jobs API, worker pool and seed job.

Keep the public review link. Give approved demo users a way to submit jobs. Use one synthetic company with Splink matching and tuned fusion for the release check. Live Jev use is approved for eligible demo data. Check the deployed worker and the provider spending limit before opening the demo.

## Parallel build map

Use one feature branch, `feat/ms4-public-rollout`. Each part gets a separate worktree outside the main clone (for example, `../trustmerge-worktrees/<part>`), a branch and a PR to that feature branch. Use its own Compose project for tests. Start commands in the part's worktree, stage files by exact path and leave other worktrees alone. Only the final PR targets `main`. Once the team agrees on access, the cloud backend and web proxy can be built at the same time.

| Wave | Part and goal | Owns | Needs first | Proof |
|---|---|---|---|---|
| 0 | Agree on access, URLs and cost | This plan and the approved release checklist | Project owner chooses the demo users, budget and retention period | Team signs off on the contract below and on a Pulumi cost estimate for Redis, Filestore and the worker |
| 1 | A. Prepare the cloud backend | `infra/cloud-run/foundation/`, `infra/cloud-run/workloads/` and their tests | Wave 0 | Pulumi preview, seed digest check and an authenticated job on the private backend |
| 1 | B. Connect a protected web demo to a private API | New web proxy code and tests under `containers/frontend/`; frontend image and nginx config | Wave 0 | Proxy integration tests with a stub token issuer and a local jobs API; identity checks for anonymous and approved users |
| 2 | Join and release | Web service wiring in `infra/cloud-run/workloads/`, release evidence and README | A and B reviewed on the feature branch | One browser job on a tagged candidate revision, a published run readable in Review, rollback rehearsal and release approval |

### Contract for A and B

Keep the existing public MS3 review service available during the trial. Put the MS4 demo behind Google identity access for the approved group. All demo users share a workspace, so use approved demo records only. General public uploads would need a separate access and data-retention design.

A exposes the private jobs API origin to B as `API_UPSTREAM`. A grants Cloud Run Invoker to the dedicated web proxy identity alongside the MCP identity. B forwards the browser's same-origin `/api/` calls to that origin and fetches a short-lived Google ID token on the server with the API origin as its audience. The current nginx proxy supplies an API key. The private service needs a valid ID token for Cloud Run IAM. The proxy overwrites incoming credentials, refreshes the token before expiry and fails closed if token acquisition fails. Keep tokens out of browser responses and logs. Test rejection of an anonymous demo request and a direct unauthenticated API request.

### Release and rollback

1. Record current traffic, revisions and image digests. Inventory the existing runs, model assets and saved review decisions. Verify those needed for the demo can be read from the new storage. Preserve the old deployment and its data.
2. Review the foundation and workload previews with the project owner. After approval, apply through Pulumi, run the seed job and confirm its digest. Enable the worker and jobs API. Check Redis connectivity, shared storage, a fresh worker heartbeat and both default methods in `/api/capabilities`.
3. Test the protected candidate from a browser. Submit one synthetic company, follow the job and open its fused record. Reload and export the run. Check that anonymous visitors cannot submit jobs through the public site. Check that the existing public review link and its sample run still work.
4. Record the commit, image digests, revision names, job ID and run ID. Have the project owner approve the release before changing public navigation or traffic. Link the protected MS4 demo from the public app.
5. If the demo fails, remove the demo link or restore the previous web revision's traffic. Stop admitting new jobs, check queued and running jobs, and retain Redis, the files and both revisions for recovery. Verify the original review page and sample export after rollback.
