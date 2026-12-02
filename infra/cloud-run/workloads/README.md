# TrustMerge on Cloud Run

This Pulumi project runs the private production MCP and jobs API services, one background worker, and the job that loads benchmark data. It uses the network, Redis and Filestore from the foundation stack. Both the API and worker mount the same share at `/data` so the worker can publish a finished run in one file move.

| Wave | Part | Owns | Needs first | Check |
|---|---|---|---|---|
| 1 | Foundation | `infra/cloud-run/foundation/` | Project owner access for apply | Pulumi preview of the VPC, Redis and Filestore |
| 1 | Runtime auth | `containers/api/` and `containers/mcp/` | — | Local API and MCP authentication tests |
| 2 | Workloads | `infra/cloud-run/workloads/` | Foundation stack outputs and the runtime auth changes | Seed job passes, then a full MCP update |

The foundation and runtime auth PRs target `main`. The workload PR uses the foundation branch to test both Pulumi projects together. After the foundation lands, point the workload PR at `main`. Apply the stacks after the runtime auth changes also land.

## Publish images

Use the reviewed commit with the runtime authentication changes and this stack. Publish linux/amd64 images to the course project's existing Artifact Registry. Tag images with the commit and use their digests in Pulumi.

```bash
registry=us-central1-docker.pkg.dev/trustmerge/trustmerge
tag=$(git rev-parse --short=12 HEAD)
docker build --platform linux/amd64 --target runtime -t "$registry/api:$tag" containers/api
docker build --platform linux/amd64 --target runtime -t "$registry/mcp:$tag" containers/mcp
docker build --platform linux/amd64 --target runtime -t "$registry/worker:$tag" -f containers/worker/Dockerfile containers
git archive HEAD infra/cloud-run/workloads data/raw/madi data/normalized/schema_mapping.csv |
  docker build --platform linux/amd64 -f infra/cloud-run/workloads/Dockerfile.seed -t "$registry/seed:$tag" -
for part in api mcp worker seed; do docker push "$registry/$part:$tag"; done
for part in api mcp worker seed; do
  digest=$(gcloud artifacts docker images describe "$registry/$part:$tag" --format='value(image_summary.digest)')
  printf '%s %s/%s@%s\n' "$part" "$registry" "$part" "$digest"
done
```

## Apply and verify

Use the team Pulumi state backend. The apply identity needs Project IAM, service-account, Secret Manager IAM and Cloud Run deploy permissions for this project.

1. Apply the foundation stack. Check that the Vertex AI API is enabled in the course project. In this folder run `npm ci` and `npm test`. Select a new production stack and set `foundationStack` to the full foundation stack name and `seedImage` to the published benchmark image digest.
2. Run `pulumi preview`, then apply the seed job. Run `gcloud run jobs execute trustmerge-seed-benchmark --project trustmerge --region us-central1 --wait` and verify it completes. It creates the shared job folders and copies the inputs into a directory named for the seed image digest. Reruns keep matching files and fail on different contents within that digest's directory.
3. Set `workerSeedImage` to the seed image digest that completed. Set `apiImage`, `workerImage`, and `mcpImage` to the published images. Set `mcpInvokers` to a JSON array of Google IAM members, such as `["user:teammate@example.edu"]`. Set `enableRuntime` to `true` and preview and apply the stack.
4. Connect to the exported `mcpUrl` with a Google ID token for the MCP service origin. Run `extract_company` on the Air Canada fixture. Confirm `update_company` and poll with `get_update` until it returns the fused record.

The MCP service can invoke the private API with its own Google identity. The API uses its own service account for Gemini. Only the API and worker can read the Redis connection secrets. Set `reviewAppUrl` when a review app can read from this same backend.

The seed loads the benchmark for Splink matching and tuned fusion. The worker reports which methods are available through `/api/capabilities`. Jev is off by default. The stack creates the secret container `trustmerge-production-jev-key`. Add the approved Jev key as a version directly in Secret Manager, then set `jevKeyVersion` to that version number and preview the stack. Only the worker identity gets access. Keep `jevKeyVersion` unset with the current MaDI-Bench seed. Before enabling live demo jobs, seed a separate synthetic benchmark, enforce the server-selected synthetic upload in the API and test that these two inputs are used together. The API accepts Jev on CSVs today. MCP submits Splink and tuned fusion. See the [data rule](../../../docs/jev.md#the-data-rule). Keep the value out of Pulumi config, shell arguments and logs. To roll back, stop new submissions, wait for active jobs to finish and scale the worker to zero before removing the version setting. Preview the IAM removal and worker update, then restore worker capacity with Jev off. Calibrated fusion requires its model on the share.

To update the benchmark, apply the new `seedImage` and run the seed job. Then update `workerSeedImage` and apply again. The running worker uses the previous benchmark until the second apply. Keep each benchmark folder for as long as a worker revision uses it.
