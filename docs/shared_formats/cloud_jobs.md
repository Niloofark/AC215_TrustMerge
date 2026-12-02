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
names a result file in the same directory. The values below illustrate the
format. Real SHA-256 values contain 64 lowercase hex characters.

```json
{
  "version": 1,
  "runId": "upload-20261202-050500-01234567",
  "files": {
    "fused.csv": {"generation": "123", "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}
  }
}
```

Every completed manifest includes `fused.csv`, `candidates.csv` and `run.json`.
It can also include `membership.csv`, `metrics.json` and `tuned_rules.json`.
Private objects use create-only writes and the root upload time as Custom-Time.

[Job schema](cloud_job.schema.json) · [Manifest schema](cloud_manifest.schema.json)
