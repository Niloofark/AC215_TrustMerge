# Automatic production releases

Mark the production PR ready for review after its last change. Pre-merge runs the full HTTP suite and two browser smoke tests on GitHub’s merge candidate, then records its Git tree. One browser test uploads a CSV, reviews a result and exports it. The other checks Jev matching and fusion using a local service. Manual and milestone runs cover the rest of the browser suite. If the PR or `main` changes, reapply the `run pre-merge` label to test the new candidate.

A merge to `main` can deploy after post-merge checks pass. The release checks that the commit came from a PR, that its final commit has release approval, and that its tree matches a successful pre-merge run. It downloads that run's four runtime images, verifies their Docker IDs against the system test result, and verifies or publishes their tags in Artifact Registry. The GKE deploy uses the registry digests. The image artifacts are kept for seven days. Run pre-merge again if they expire before the merge.

The release deploys to the GKE cluster `trustmerge` through the apps stack (`infra/gke/apps`, stack `production`). It sets `apiDigest`, `frontendDigest`, `mcpDigest`, `workerDigest` and `jevSecretVersion`, then previews with a saved plan. The plan may only update the `review-app`, `review-api`, `jobs-web` and `mcp` Deployments and the `ms4-worker-job` ConfigMap, matched by type and name; anything else, including same-named Services, stops the release. Apply other infrastructure changes through the apps stack before release. The deploy job installs Node 22 and the apps stack's locked dependencies before it gets cloud credentials, and has 60 minutes to finish.

After `pulumi up --plan`, the release waits for each Deployment rollout. New pods get traffic only once they pass their health checks. It then checks `https://app.<domain>/api/health` and `/api/runs`, the public job form and its capabilities (including job-store reachability and Jev) when `publicAccess` is on, and `https://mcp.<domain>/healthz`. These checks use the existing sample runs and submit no jobs. If a release fails once `pulumi up` has started, the workflow restores the previous apps config, waits for the rollouts and logs each result. A failed preview or plan check changes nothing, so it restores nothing. Rerunning a release compares the registry digests with the Deployment images and the worker Job template, the plan and the saved configuration. If they match, it checks service health and exits without changes.

If `pulumi up --plan` rejects Kubernetes plans, set the repository variable `TM_RELEASE_TARGETED_UP` to `1`; the release step reads it. The release then keeps the same plan check, runs `pulumi up --target` on the five allowed resources, and fails if a second preview still shows changes.

For the live test, use a temporary `KUBECONFIG` and run `gcloud container clusters get-credentials trustmerge --zone us-central1-a --project trustmerge`. Verify that the active user runs `gke-gcloud-auth-plugin` and keep the same `KUBECONFIG` for `pulumi preview --refresh --save-plan` with the release config. Record the step for `pulumi:providers:kubernetes::gke`. If it shows `update`, stop and tell the lead: `TM_RELEASE_TARGETED_UP` does not fix a provider update.

## Approve a release

A teammate with write access can approve the final PR commit in a review before merge. On PRs authored by `farzingkh`, Farzin can also give release approval before or after merge. Get the full PR head SHA with `gh pr view NUMBER --json headRefOid --jq .headRefOid`. From that account, post a new PR conversation comment containing only:

```text
/approve-release <full PR head SHA>
```

Replace the placeholder with the 40-character SHA. The comment must be visible and unedited. A maintainer can hide an approval comment to withdraw it before verification. If the PR head changes, post a new approval. The gate checks current write access and checks pre-merge review decisions. An open request for changes from a writer after merge also blocks author approval. The comment records release approval only. The team still reviews PRs before merging.

## Recover a stopped release

- **Missing approval on an earlier merge.** Review the original PR and the merge diff against its first parent. A writer or admin who neither opened the PR nor authored or committed any of its commits can post a new conversation comment on that PR containing only `/approve-release-history <40-character merge SHA>`. Use `gh pr view NUMBER --json mergeCommit --jq .mergeCommit.oid` for the merge SHA, not the branch head. Each comment covers one earlier merge. It must be posted after the merge, unedited and visible. Minimize the comment to withdraw it before verification. If GitHub cannot identify all authors and committers or returns 250 commits (its limit), this approval route is unavailable.
- **Outstanding change requests.** A writer's unresolved pre-merge request must be dismissed; a post-merge approval cannot replace it. A post-merge request blocks comment approval until that reviewer submits a newer approval or the request is dismissed.
- **Current release.** The history command cannot approve the current PR or replace pre-merge tests. Obtain the usual approval above. Once all earlier merges have approval, run the release for the current tip of `main` using a workflow revision that supports the command. If an approval checkpoint expires, the gate checks history again starting at `17d00065` and rechecks reviewer permissions.
- **Registry tag mismatch.** The release stops if the image tagged with the commit differs from the tested image. Check the pre-merge run and registry history. A fresh approved PR with a new commit and tested images gives the release a new tag without replacing the old one.
- **Infrastructure changes during release.** Pulumi checks the saved plan against refreshed state before applying it. Inspect the failed run and any rollback messages. Once the stack is stable, rerun the release to build a fresh plan.

## Find the production stacks

The Pulumi programs are in Git. Their production checkpoints are in the private, versioned Cloud Storage bucket `gs://trustmerge-pulumi-state-587577989771`, encrypted with the TrustMerge Cloud KMS key. Each Pulumi project has its own stack named `production`. [State bucket guide](../state/README.md)

| What it manages | Program in Git | Checkpoint in the bucket |
|---|---|---|
| GitHub release identity and permissions | [Release program](Pulumi.yaml) | `.pulumi/stacks/trustmerge-cloud-run-release/production.json` |
| Public job service and worker | [Public jobs program](../public-jobs/Pulumi.yaml) | `.pulumi/stacks/trustmerge-ms4-public-jobs/production.json` |
| GKE workloads | [Apps program](../../gke/apps) | `.pulumi/stacks/trustmerge-gke-apps/production.json` |

From the repository root, use a Google identity with access to the state bucket to read the saved release outputs.

```bash
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
pulumi --cwd infra/cloud-run/release stack output --stack production
```

## Configure GitHub access once

The release identity already exists in the TrustMerge project. To change its permissions, preview and apply the existing stack from this directory with a TrustMerge administrator identity. That identity needs `roles/storage.admin` on the state bucket, because the stack changes the bucket's IAM grants.

```bash
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
pulumi preview --stack production
pulumi up --stack production
```

For first-time setup in a fresh backend, run `pulumi stack init production --secrets-provider gcpkms://projects/trustmerge/locations/us-central1/keyRings/trustmerge-pulumi/cryptoKeys/state` before the preview.

The stack lets the release workflow on `main` use short-lived credentials. It grants cluster viewer access (Kubernetes rights come from the `release-rollout` Role in the cluster stack), the image registry, and the production apps and public jobs state, but not the cluster stack state. The Cloud Run grants stay until a later cleanup. Secret Manager access in CI covers Jev version status. The worker reads the key at runtime.

Set the repository variable `TRUSTMERGE_JEV_SECRET_VERSION` to an enabled version of `trustmerge-ms4-jev`. The value is the version number. Leave the variable empty to keep the apps stack's `jevSecretVersion`, or set it to `off` to disable Jev on the next release. For an immediate change, set `jevSecretVersion` on the apps stack (`infra/gke/apps`, stack `production`), apply it, and update the variable before the next release.
