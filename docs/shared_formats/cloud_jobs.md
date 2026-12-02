# On-demand job records

The API creates `jobs/{job_id}` in Firestore. It writes the 16-character hex
`jobId`, `ownerSubject`, `sourceName`, `state: queued`, `stage: queued` and
`inputsReady: false`. The Firestore timestamps `createdAt`, `rootCreatedAt`
and `expiresAt` record acceptance, the root upload time and its expiry.
A new job expires 30 days after its root upload. Dispatch retries keep those times.
The API marks inputs ready only after both private objects exist.

The worker sets `state: running`, a unique `attemptId` and a `leaseUntil`
timestamp in one transaction. It preserves the first `startedAt` timestamp
across claims. A terminal write sets `finishedAt`. Failure stores a job
`errorCode` and the stage that failed. Success sets `state: succeeded`,
`stage: done`, `runId`, `manifestPath` and `manifestGeneration`.

The manifest is stored at `jobs/{job_id}/attempts/{attemptId}/manifest.json`.
Resolve this exact generation from the succeeded job document. Each entry
names a result file in the same directory. See the [complete example](examples/cloud_manifest.json).

Every completed manifest includes `fused.csv`, `candidates.csv` and `run.json`.
It can also include `membership.csv`, `metrics.json` and `tuned_rules.json`.
Private objects use create-only writes and the root upload time as Custom-Time.

[Job schema](cloud_job.schema.json) · [Manifest schema](cloud_manifest.schema.json)

The signed-in API checks the owner and expiry on a status read. For an expired running lease, it re-reads the job in a transaction and sets `state: failed`, `errorCode: worker_lost` and `finishedAt`. A status read never dispatches. An already dispatched worker can claim the expired lease first. The transaction then sees the new lease and preserves it. After a terminal state commits, a worker cannot publish or reclaim it. [API adapter PR](https://github.com/Niloofark/AC215_TrustMerge/pull/76)

Both services use the Cloud Run host UTC clock for lease timestamps. The worker also uses a monotonic clock to budget its own execution. Publication uses create-only uploads with automatic retries disabled. If the response is lost, the attempt remains unpublished and expires with the job.
