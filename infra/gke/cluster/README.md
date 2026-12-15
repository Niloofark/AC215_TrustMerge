# TrustMerge GKE cluster

Pulumi project `trustmerge-gke-cluster`, stack `production`. It creates the cluster and everything at cluster level. The `infra/gke/apps` stack deploys the workloads; it does not read this stack's state.

## What it creates

- The `container` API.
- Network `trustmerge-production` and subnet `trustmerge-production-gke` (nodes 10.77.0.0/24, pods `gke-pods` 10.78.0.0/17, services `gke-services` 10.78.128.0/20, Private Google Access on).
- Cloud Router and Cloud NAT for that subnet, so per-job workers on private nodes can reach OpenRouter.
- Node account `tm-gke-nodes` with project-level `roles/container.defaultNodeServiceAccount` and `roles/artifactregistry.reader`.
- Cluster `trustmerge` in `us-central1-a`: Regular channel, Dataplane V2, Workload Identity, the GCS FUSE CSI add-on, private nodes with a public endpoint, deletion protection, and no upgrades from 2026-12-13 to 2027-01-11.
- Node pool `general` (e2-standard-2, 2 to 4 nodes) and node pool `batch` (e2-highmem-4, 0 to 3 nodes, taint `trustmerge.dev/batch=true:NoSchedule`, no Spot).
- Global static IP `trustmerge-gke`. No domain is bought: output `domain` is the IP with dashes plus `.sslip.io` (for example `34-1-2-3.sslip.io`), and sslip.io resolves `app.`, `jobs.` and `mcp.` under it to the IP.
- Namespace `trustmerge` with service accounts `review-app`, `review-api`, `jobs-web` and `mcp`, Secret `api-key`, and Role `release-rollout` bound to `tm-github-release@`.
- Namespace `ms4-jobs` (Pod Security `baseline` enforced) with service account `ms4-worker`, Role `job-dispatcher` bound to `trustmerge/jobs-web`, a ResourceQuota (30 Jobs, 3 pods), and a ValidatingAdmissionPolicy that limits the Jobs `jobs-web` may create.
- Workload Identity bindings for `review-api`, `jobs-web` and `ms4-worker`.

Protected: the network, subnet, cluster and static IP. Outputs: `clusterName`, `clusterLocation`, `staticIpName`, `staticIpAddress`, `appNamespace`, `domain`. None hold secret values.

## Config

| Key | Meaning |
|---|---|
| `gcp:project` | Must be `trustmerge`. |
| `apiKeyVersion` | Numeric version of Secret Manager secret `trustmerge-api-key`. The key value it reads is kept as a Pulumi secret. |
| `workerEnvNames` | Env names the worker Job template may set. `TM_CLOUD_JOB_ID` is always allowed. |

`Pulumi.yaml` sets `gcp:project` and `workerEnvNames`. If the apps stack's Job template adds an env name, add it here and apply this stack first.

## Preview and apply (Farzin approves each apply)

Apply the cluster stack first, then have a human apply the apps stack, then run releases. The first apps apply creates the `ms4-worker-job` ConfigMap; the release identity may update it but cannot create it.

The owner's step-0 grants come first. Use an isolated gcloud configuration and the key Farzin provides:

```bash
export CLOUDSDK_CONFIG="$(mktemp -d)"
gcloud auth activate-service-account --key-file=<key provided by Farzin>
export GOOGLE_APPLICATION_CREDENTIALS=<key provided by Farzin>
gcloud components install gke-gcloud-auth-plugin
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
npm ci
pulumi stack init production \
  --secrets-provider=gcpkms://projects/trustmerge/locations/us-central1/keyRings/trustmerge-pulumi/cryptoKeys/state
pulumi config set apiKeyVersion <version>
pulumi preview
pulumi up
```

## Required post-apply checklist

1. Run `pulumi preview` again. Check that neither `privateClusterConfig` nor `nodeConfig` shows a diff.
2. Describe the cluster with `gcloud container clusters describe trustmerge --zone us-central1-a` and check resolution with `dig +short "app.$(pulumi stack output domain)"`.
3. Point your kubeconfig at `trustmerge` in `us-central1-a`. Run `kubectl get validatingadmissionpolicy ms4-worker-job -o jsonpath='{.status.typeChecking}'`. It must print no warnings (blank or an empty object).
4. From this directory, run `bash admission-tests/run.sh` as an administrator who can impersonate `jobs-web`. Record the output as apply evidence. The runner submits every fixture with `kubectl create --dry-run=server --as=system:serviceaccount:trustmerge:jobs-web -n ms4-jobs -f <file>`. The valid apps-template fixture must be accepted. Each policy rule has at least one negative fixture, and the runner checks that the policy denies each one with that rule's message. Cases include a failure policy, no batch selector, explicit affinity, reduced resource requests, extra parallelism, overridden args and an empty env value. `npm test` checks that the runner's cases, the fixture files and the policy rules match. These dry runs do not create Jobs or pull images.

To rotate the API key, set the new `apiKeyVersion`, apply, then restart the Deployments that read it.

## Tests

```bash
npm ci --ignore-scripts --no-audit
npm test
```

The tests use Pulumi mocks and make no cloud calls.
