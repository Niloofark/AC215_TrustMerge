# TrustMerge production foundation

This Pulumi stack prepares private network and storage resources in `trustmerge` and `us-central1`.
It stores Redis credentials in Secret Manager and exports resource names and addresses for the workload stack.

It creates:

- an isolated VPC and `/24` subnet for Cloud Run Direct VPC egress;
- one 1 GiB, highly available Redis instance with Redis AUTH, TLS server authentication, and 12-hour RDB snapshots;
- a Secret Manager Redis URL and CA bundle. The URL points `redis-py` at `/secrets/redis-ca/ca.pem` and keeps certificate verification enabled;
- one private zonal NFS Filestore share with 100 GiB and fixed 2,000 IOPS; and
- the Compute Engine, Cloud Filestore, Memorystore, Secret Manager, Cloud Run, and Vertex AI APIs.

Redis and Filestore use direct peering.

## Before preview or apply

Use Node 22 or newer. Install the pinned dependencies. The no-apply provider preview used a temporary local backend. Production must use the team-managed Pulumi backend and its configured secrets provider: the Redis URL and CA bundle are Pulumi secrets and are stored in the stack state in encrypted form.

```bash
npm ci
pulumi login <team-managed-backend>
pulumi stack init production
pulumi config set gcp:project trustmerge
pulumi config set trustmerge-cloud-run-foundation:region us-central1
pulumi config set trustmerge-cloud-run-foundation:zone us-central1-a
pulumi preview
```

The platform team must provide the approved backend URL, production stack name, and secrets-provider setup before `pulumi stack init`. Keep that provider when creating or selecting the stack.

The defaults are deliberate. `Pulumi.yaml` sets `gcp:project` to `trustmerge`, region to `us-central1`, and zone to `us-central1-a`. The program has the same defaults and rejects another project or region. Set matching values explicitly for a clear production preview.

Use a Google Cloud identity that can enable the listed APIs and create VPC networks and subnets, Memorystore instances, Filestore instances, and Secret Manager secrets in `trustmerge`. It must also be allowed to read the Pulumi state backend. Confirm quota for Redis and Filestore before `pulumi up`.

Review the preview before running `pulumi up`. After the first apply, check that a second preview shows no changes. Resource protection guards the production network, data and secrets against deletion.

The only outputs are safe connection details: VPC/subnet names and IDs, Redis host and port, secret names and versions, and NFS address and share name. Pulumi does not export the Redis AUTH string, Redis URL, or CA contents.

The Cloud Run workload must mount the Redis CA secret at `/secrets/redis-ca/ca.pem`, read the Redis URL secret, and use a dedicated runtime identity with `roles/secretmanager.secretAccessor` on both secrets. This foundation does not create that identity or grant it access.

## Redis CA refresh

Memorystore can publish more than one CA during certificate rotation. This stack joins every current CA into one PEM bundle. Run these commands in order when Google publishes a new CA:

```bash
pulumi refresh
pulumi preview
pulumi up
```

Then apply the workload stack so it mounts the new `redisCaSecretVersion`. Do not retire an older secret version until every running workload revision uses the new version. Pulumi abandons old Secret Manager versions instead of deleting or disabling them.

## Filestore size and performance

The 100 GiB ZONAL tier and fixed 2,000 IOPS are intentional. Current Google Cloud [Filestore limits](https://cloud.google.com/filestore/docs/limits) allow ZONAL shares from 100 GiB. Google Cloud [service-tier rules](https://cloud.google.com/filestore/docs/service-tiers) require custom performance below 1,024 GiB and allow fixed IOPS from 2,000. This is the smallest supported fixed-IOPS setting, so do not raise capacity or IOPS without an approved cost change.

The NFS export is limited to the Cloud Run subnet, `10.76.0.0/24`. It is read-write with `NO_ROOT_SQUASH`, so the seed workload can set file ownership with `chown`. This is not an added service or a cost change. Google Cloud documents `NO_ROOT_SQUASH` as the default export behavior, but an explicit rule prevents other VPC subnets from mounting this share. See [Filestore access control](https://cloud.google.com/filestore/docs/access-control).
