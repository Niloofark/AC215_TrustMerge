# TrustMerge apps on GKE

Pulumi project `trustmerge-gke-apps`, stack `production`. It deploys the TrustMerge workloads to namespace `trustmerge` on the GKE cluster `trustmerge`:

- `review-app`: the review site, 2 pods. nginx adds the API key and forwards `/api/` to `review-api`.
- `review-api`: 1 pod. It reads runs from bucket `trustmerge-data` through a read-only GCS FUSE mount at `/data/gcs`. Only `review-app` pods can reach it, on port 9000.
- `jobs-web`: the public job form, 2 pods. Each pod runs nginx and the API. The API creates one worker Job per submission in `ms4-jobs` from ConfigMap `ms4-worker-job`. Kubernetes deletes each finished Job an hour after it ends (`ttlSecondsAfterFinished: 3600`). A change to the template, including `demoEndsAt`, rolls `jobs-web`. No pod automounts a service account token. Only the `jobs-web` `api` container gets one, read-only at `/var/run/secrets/kubernetes.io/serviceaccount`: a projected token for the default API audience that expires after 3600 s, `ca.crt` from ConfigMap `kube-root-ca.crt`, and the namespace. The `frontend` container has no credentials.
- `mcp`: the MCP server at `https://mcp.<domain>/mcp`, 1 pod. It binds the pod IP through `TM_MCP_HOST` (`status.podIP`), checks Google ID tokens itself and calls the API through `review-app`. `/healthz` answers without a token for the health checks. Because it listens only on the pod IP, `kubectl port-forward` to the pod may not reach it, since port-forward connects on the pod's loopback. Test through `https://mcp.<domain>` instead.
- One Ingress on the static IP `trustmerge-gke`, with an HTTPS redirect and a ManagedCertificate for `app`, `jobs` and `mcp`. The certificate always lists all three hosts, so opening or closing the form does not reissue it.

The cluster stack (`infra/gke/cluster`) creates the namespaces, service accounts, Secret `api-key` and the release Role, and exports the `sslip.io` hostname for the static IP. No purchased domain or separately managed DNS records are needed. This stack does not read the cluster stack's state. Its Kubernetes provider uses your current kubeconfig context, and it stops unless that context is `gke_trustmerge_<clusterLocation>_trustmerge`.

The provider passes `kubeconfig: ""` so the Pulumi SDK does not save the invoking machine's `KUBECONFIG` path in stack state. Keep `KUBECONFIG` set to the current runner's file for the entire preview and update. The provider reads that file at runtime and still pins the expected GKE context.

## Config

| Key | Value |
|---|---|
| `clusterName` | `trustmerge` |
| `clusterLocation` | `us-central1-a` |
| `staticIpName` | `trustmerge-gke` |
| `domain` | The cluster stack's `domain` output: `<static-ip-with-dashes>.sslip.io`, e.g. `34-1-2-3.sslip.io`. Use the bare hostname without a scheme, path, or trailing dot. The Ingress adds the `app.`, `jobs.`, and `mcp.` prefixes. |
| `apiDigest`, `frontendDigest`, `mcpDigest`, `workerDigest` | 64 hex characters of each image's registry digest, without `sha256:` |
| `jevSecretVersion` | Empty, or the number of the `trustmerge-ms4-jev` secret version. When empty, `TM_CLOUD_JEV_SECRET_VERSION` is omitted from both the worker Job template and the `jobs-web` API environment. |
| `demoEndsAt` | ISO time with a timezone (`Z` or `±HH:MM`), the same value as the public-jobs stack. It goes to the `jobs-web` API and the worker Job template. A past time is allowed; the API then refuses new jobs. |
| `publicAccess` | Defaults to `false`: no `jobs` host on the Ingress and no Submit a job link on the review site. `true` adds both. |
| `mcpPrincipals` | Comma list of the emails that may call MCP, without `user:` |

The release sets only the four digests and `jevSecretVersion`. It may only update the Deployments `review-app`, `review-api`, `jobs-web` and `mcp`, and ConfigMap `ms4-worker-job`.

Output `workerEnvNames` lists the env names in the worker Job template. The cluster's admission policy allows those names plus `TM_CLOUD_JOB_ID`.

## Test

```bash
npm ci --ignore-scripts --no-audit
npm test
```

The tests use Pulumi mocks. They need no cloud access and no cluster.

## Publish bootstrap images

The first apply needs images built from the PR head. Publish linux/amd64 images and read their digests:

```bash
registry=us-central1-docker.pkg.dev/trustmerge/trustmerge
revision=$(git rev-parse HEAD)
tag=${revision:0:12}
for part in api frontend mcp; do
  git archive "$revision:containers/$part" |
    docker build --platform linux/amd64 --target runtime -t "$registry/$part:$tag" -
done
infra/cloud-run/public-jobs/worker-image/build.sh "$revision"
docker tag "trustmerge-ms4-worker:$tag" "$registry/ms4-worker:$tag"
for part in api frontend mcp ms4-worker; do docker push "$registry/$part:$tag"; done
for part in api frontend mcp ms4-worker; do
  gcloud artifacts docker images describe "$registry/$part:$tag" --format='value(image_summary.digest)'
done
```

## Apply and verify

Farzin approves each step. Use a separate gcloud configuration so your own login stays untouched: set `CLOUDSDK_CONFIG` to a new empty folder outside the repo, then activate the deploy key that Farzin provides. Use the team Pulumi state backend.

1. Publish the bootstrap images as above.
2. Run `gcloud container clusters get-credentials trustmerge --zone us-central1-a --project trustmerge`. Set every config key above with `pulumi config set`.
3. Run `pulumi preview`. Check that it only creates resources. Then run `pulumi up`.
4. Wait until `kubectl get managedcertificate trustmerge -n trustmerge` shows `Active`. This can take up to an hour after DNS resolves.
5. Check the hosts: `curl -fsS https://app.<domain>/api/health` and, with `publicAccess`, `curl -fsS https://jobs.<domain>/api/health`. Check that `curl -fsS https://mcp.<domain>/healthz` returns 200 and that `curl -s -o /dev/null -w '%{http_code}' https://mcp.<domain>/mcp` returns 401 without a token.
6. Check the release rights: `kubectl auth can-i --list --as=tm-github-release@trustmerge.iam.gserviceaccount.com -n trustmerge`.

## Close the public form

The usual way is `pulumi config set publicAccess false`, then `pulumi up`. It removes the `jobs` host and the review site's link.

If that cannot run (a failing check, a preview error, a broken image), stop new submissions directly. You need cluster admin rights; the release account cannot do this.

```bash
kubectl -n trustmerge scale deployment/jobs-web --replicas=0
```

Verify from outside that the form and submission endpoint are unavailable. Let running Jobs finish. Set `publicAccess` to `false` and `demoEndsAt` to a past time before the next `pulumi up` restores the pods. Verify both endpoints again after the rollout.

## Plan the real test window

Farzin runs the approved real test. This README lists no live steps for it.

- **Cold start.** A worker Job has 900 s (`activeDeadlineSeconds`). A run needs up to 570 s, so starting the pod, including a cold batch node, must take 330 s or less. For each job, record when it was submitted, when the Job was created, when the pod was scheduled, when the container started, and when it finished. If a start takes more than 330 s, stop the test and report it. Do not raise the 900 s.
- **Deadline.** `demoEndsAt` is a hard stop for both the API and the worker, and nothing extends it. Accept no public submissions in the last 900 s before it. Close the public form by `demoEndsAt` minus 900 s with the separately approved close (`publicAccess` to `false`, then `pulumi up`). A job accepted just before the close still has its full 900 s before the hard stop. Pick `demoEndsAt` so the test, plus that 900 s margin, fits before it.
