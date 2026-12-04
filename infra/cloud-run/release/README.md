# Automatic Cloud Run releases

Mark the production PR ready for review after its last change. Pre-merge runs the full HTTP suite and two browser smoke tests on GitHub’s merge candidate, then records its Git tree. One browser test uploads a CSV, reviews a result and exports it. The other checks Jev matching and fusion using a local service. Manual and milestone runs cover the rest of the browser suite. If the PR or `main` changes, reapply the `run pre-merge` label to test the new candidate.

A merge to `main` can deploy after post-merge checks pass. The release checks that the commit came from a PR, that its final commit has release approval, and that its tree matches a successful pre-merge run. It downloads that run's four runtime images, verifies their Docker IDs against the system test result, and verifies or publishes their tags in Artifact Registry. Cloud Run updates use the registry digests. The image artifacts are kept for seven days. Run pre-merge again if they expire before the merge.

The release updates the review API and web app, the public job service and worker, and the private MCP staging service. It previews the two existing public jobs resources through Pulumi and keeps the current demo cutoff and retention settings. Apply new infrastructure resources through the public jobs stack before release. The Jev secret and its worker grant already exist in that stack.

The review services use preview revisions before they receive traffic. The frontend preview calls the live API. The release checks the new frontend and API together after promotion. Cloud Run must accept the MCP revision before it receives traffic. The manual deploy script also promotes the revision it deploys.

The release reads the live public job form, its capabilities (including job-store reachability), and the review API through the web app. This check uses the existing sample runs and submits no jobs. If a release fails after traffic changes, the workflow tries to restore the previous traffic and public job configuration. Its log shows whether each restore succeeded. Rerunning a release checks the registry digests, the revisions receiving traffic, the public jobs plan and the saved configuration. If they match, it checks service health and exits without changing traffic.

## Approve a release

A teammate with write access can approve the final PR commit in a review before merge. On PRs authored by `farzingkh`, Farzin can also give release approval before or after merge. Get the full PR head SHA with `gh pr view NUMBER --json headRefOid --jq .headRefOid`. From that account, post a new PR conversation comment containing only:

```text
/approve-release <full PR head SHA>
```

Replace the placeholder with the 40-character SHA. The comment must be visible and unedited. A maintainer can hide an approval comment to withdraw it before verification. If the PR head changes, post a new approval. The gate checks current write access and checks pre-merge review decisions. An open request for changes from a writer after merge also blocks author approval. The comment records release approval only. The team still reviews PRs before merging.

## Recover a stopped release

- **Missing approval.** Check the PR and commit named in the error. A later approved PR cannot release changes from an earlier unapproved merge. For a PR authored by `farzingkh`, post the approval on that PR and rerun the failed release for the current tip of `main`. The run must use a version of the gate that supports author approval. Otherwise, open a recovery PR that restores the exact last approved tree, have a teammate approve it, and run pre-merge. Then submit the intended changes in a fresh PR. The release workflow records approved history after verifying the merged tree. If its checkpoint expires, the gate checks the main history again starting at the verified production commit `17d00065`. If a past reviewer has since lost write access, their approval will no longer qualify during that recheck. The error names the first affected commit.
- **Registry tag mismatch.** The release stops if the image tagged with the commit differs from the tested image. Check the pre-merge run and registry history. A fresh approved PR with a new commit and tested images gives the release a new tag without replacing the old one.
- **Infrastructure changes during release.** Pulumi checks the saved plan against refreshed state before applying it. Inspect the failed run and any rollback messages. Once the stack is stable, rerun the release to build a fresh plan.

## Find the production stacks

The Pulumi programs are in Git. Their production checkpoints are in the private, versioned Cloud Storage bucket `gs://trustmerge-pulumi-state-587577989771`, encrypted with the TrustMerge Cloud KMS key. Each Pulumi project has its own stack named `production`. [State bucket guide](../state/README.md)

| What it manages | Program in Git | Checkpoint in the bucket |
|---|---|---|
| GitHub release identity and permissions | [Release program](Pulumi.yaml) | `.pulumi/stacks/trustmerge-cloud-run-release/production.json` |
| Public job service and worker | [Public jobs program](../public-jobs/Pulumi.yaml) | `.pulumi/stacks/trustmerge-ms4-public-jobs/production.json` |

From the repository root, use a Google identity with access to the state bucket to read the saved release outputs.

```bash
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
pulumi --cwd infra/cloud-run/release stack output --stack production
```

## Configure GitHub access once

The release identity already exists in the TrustMerge project. To change its permissions, preview and apply the existing stack from this directory with a TrustMerge administrator identity.

```bash
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
pulumi preview --stack production
pulumi up --stack production
```

For first-time setup in a fresh backend, run `pulumi stack init production --secrets-provider gcpkms://projects/trustmerge/locations/us-central1/keyRings/trustmerge-pulumi/cryptoKeys/state` before the preview.

The stack lets the release workflow on `main` use short-lived credentials. It grants access to the existing Cloud Run services, worker job, image registry, and production public jobs state. Secret Manager access in CI covers Jev version status. The worker reads the key at runtime.

Set the repository variable `TRUSTMERGE_JEV_SECRET_VERSION` to an enabled version of `trustmerge-ms4-jev`. The value is the version number. Leave the variable empty to keep the stack's Jev setting, or set it to `off` to disable Jev on the next release. For an immediate change, use the public jobs rollback steps and update the variable before the next release. [Public jobs runbook](../public-jobs/README.md#rollback)
