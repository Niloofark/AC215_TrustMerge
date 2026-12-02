# One-company Cloud Run pilot

The pilot runs the existing worker's ingestion, Splink matching and tuned fusion on one fixed synthetic upload and the small benchmark used in worker CI. It checks for the synthetic company exactly once in the fused results. It publishes a ZIP with the fused rows, candidates, membership and run metadata. This pilot measures the Cloud Run execution and export path. The browser, job API, Firestore dispatch and Jev have separate release checks. The pilot uses the fixed attempt name `pilot`. It has no Firestore job, lease or manifest pointer. The API should ignore this pilot prefix and let the bucket lifecycle remove it.

## Local preflight

From the repository root, build and run the pilot with the network disabled. The build script sends only the files needed by the pilot when it builds the final image. Both image stages use committed files from `HEAD`. The container prints the export checksum and discards its temporary ZIP on exit.

```bash
infra/cloud-run/pilot/build.sh
docker run --rm --network none --cpus 4 --memory 16g trustmerge-ms4-pilot:local --local-export /tmp/preflight.zip
```

## Cloud configuration

Use the TrustMerge state backend and KMS secrets provider from the [bootstrap runbook](../state/README.md). Apply the [demo data stack](../demo-data/README.md) first. Select the pilot project in this directory and its `production` stack.

| Stack setting | Value |
|---|---|
| `imageDigest` | The 64 hex digits of the published `ms4-pilot` image digest in the TrustMerge Artifact Registry |
| `jobId` | A 16-character lowercase hex ID for this upload |
| `createdAt` | The original upload time in UTC, RFC 3339 |
| `endsAt` | The end of the approved demo window in UTC, RFC 3339 |

The service account can create one object by name before the deadline. The upload uses a generation precondition, so it fails if that name exists. Its original upload time sets the retention clock. One execution starts one task with 4 vCPUs, 16 GiB of memory, a ten-minute timeout and zero automatic retries. Applying Pulumi creates the job definition. It does not execute it.

For a new approved pilot, inspect existing executions before starting it. After submission, poll that same execution. Verify a success count of one and a retry count of zero. Download the reported object **generation** from the private demo bucket. Check its `customTime`, its SHA-256 against the worker's final log, all four archive members and the synthetic company in `fused.csv`. A second execution consumes another job and cannot overwrite the first export.

## Verified cloud execution

On 1 December 2026 (Vancouver), `trustmerge-ms4-pilot-gzgpc` in `us-central1` completed one task with zero retries. Cloud Run took 3 minutes 25 seconds from execution creation to completion. The image built from the pilot files in `5fc7a1a` took 51 seconds to import. Later preflight guard changes were tested locally. The execution's start-to-completion time was 2 minutes 28 seconds. Cloud Monitoring recorded 60 billable instance-seconds. At 4 vCPUs and 16 GiB, the published Iowa rates give **US$0.00624 for compute before credits**. The one memory sample was about 231 MiB. A single sample does not establish peak RAM. [Execution](https://console.cloud.google.com/run/jobs/executions/details/us-central1/trustmerge-ms4-pilot-gzgpc?project=trustmerge) · [Cloud Run pricing](https://cloud.google.com/run/pricing)

| Check | Result |
|---|---|
| Image digest | `sha256:4c8a04e85097f780006e066ca0897e8b58eff59d2aea9a48ad73911b600c8f69` |
| Pilot job ID | `9dec2347a1a9db60` |
| Archived run | `smoke-20261202-040349` |
| Private export generation | `1796184240815826`, 342,967 bytes |
| Export contents | 4 files, 1,999 fused rows including exactly one synthetic company |
| SHA-256, downloaded generation and worker log | `20ecae35276b70154ea599463806c4203b23e3c4dff780ed046a76b9745852be` |
| Object retention clock (`customTime`) | 2 December 2026 at 03:59:39 UTC |
| Jev calls in this execution | 0 |

Pulumi reported zero changes on refresh for all three live stacks. Firestore reported active TTL policies for jobs, submissions and reviews. The public MS3 home page and run list both returned HTTP 200. Signed-in browser submission, review and export of an on-demand job remain release gates.
