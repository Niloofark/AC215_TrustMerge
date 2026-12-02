# MS4 demo data

This Pulumi project defines the storage for the 30-day on-demand demo in `trustmerge`, region `us-central1`. The API and the worker will use the bucket for files and the named Firestore database for job status. Browser users reach both through the API. This stack grants no access and starts no compute.

## Storage contract for the API and worker

The public jobs API derives `ownerSubject` by hashing the browser cookie. Use the existing [job spec](../../../docs/shared_formats/job_spec.schema.json), job IDs and public API states. For a new upload, set `expiresAt` once to the root job spec's `created_at` plus 30 days. Use a Firestore Timestamp in all three collections. Store documents at the top level.

| Store | Path | Contents and ownership |
|---|---|---|
| Firestore | `jobs/{job_id}` | The API creates the queued job. The worker claims it in a transaction. Track the attempt ID, lease deadline and state. Set the result manifest path and its object generation in the transaction that marks the job succeeded. |
| Firestore | `submissions/{digest}` | The API records the job ID, request digest and expiry. Use the SHA-256 hex digest of the UTF-8 JSON array `[ownerSubject, idempotencyKey]`, serialized without whitespace or ASCII escapes. Create this document and the job in one transaction before dispatch. For a replay, return the existing job if the request matches. Reject a different payload with the same key. |
| Firestore | `reviews/{digest}` | Store one decision with its job ID, sequence and original expiry. Derive the ID the same way from `[jobId, str(sequence)]`. |
| Cloud Storage | `jobs/{job_id}/input/` | Private input objects and the validated spec. Workers can process the job only after its inputs are complete. |
| Cloud Storage | `jobs/{job_id}/attempts/{attempt_id}/` | Private results for one execution, including its manifest. Create objects with a generation-match precondition of zero. Only the attempt that still owns the lease may publish its manifest pointer. Readers resolve results from the succeeded job. |

If dispatch fails or its reply is lost, retry against the same job ID. An execution must claim the lease before running the pipeline. A stale attempt cannot replace a published result. The server must check the job expiry before starting work, serving results, accepting a review or exporting. New reviews and retries of dispatch inherit the original expiry. Stop accepting new jobs when the demo closes.

A future retry route can retry a failed, unexpired job. The public demo uses same-key replays for interrupted dispatches. In one transaction, check the parent and set its `retryChildId` when creating the child job and its submission record. Concurrent retries must resolve to that same child. Every child in a retry chain inherits the root job's `expiresAt` and original `created_at` for storage retention. The child's own job spec still records when that child was created. Retrying on day 29 leaves one day to read the result.

Set Cloud Storage's `Custom-Time` metadata to the root job spec's `created_at` on every upload, including later results. The lifecycle rules remove eligible objects 30 days after that time. An object-age rule also cleans up abandoned uploads without metadata. Versioning and soft delete are disabled for this disposable bucket. The demo bucket uses Google-managed encryption at rest. The dedicated state bucket uses the project-owned key for Pulumi checkpoints.

Cloud Storage lifecycle and Firestore TTL run asynchronously. The API must hide expired records as soon as they expire, including in lists. Before opening access, test expiry and verify deletion from both stores. A hard deadline for physical deletion requires an explicit purge before the deadline and a check of both stores afterward. [Cloud Storage lifecycle](https://cloud.google.com/storage/docs/lifecycle) · [Firestore TTL](https://cloud.google.com/firestore/docs/ttl)

## Preview

After setting up the [private state backend](../state/README.md), run these commands from this directory with the TrustMerge deployment identity. For the first preview, an isolated local backend can also be used as described in the state runbook.

```bash
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
pulumi stack init production --secrets-provider gcpkms://projects/trustmerge/locations/us-central1/keyRings/trustmerge-pulumi/cryptoKeys/state
pulumi preview --stack production
```

Select the existing stack on later runs. Before applying, confirm that the bucket and named database are dedicated to this demo. Verify the three TTL policies are active before enabling uploads. Apply only after the owner approves the quoted rollout. For teardown, close admissions and verify that all demo data has expired or been purged. Then disable database deletion protection through Pulumi before removing the disposable resources. Keep the separate state stack.
