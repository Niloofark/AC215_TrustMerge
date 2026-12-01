# TrustMerge production foundation

This Pulumi stack prepares private network and storage resources in `trustmerge` and `us-central1`.
It stores Redis credentials in Secret Manager and exports resource names and addresses for the workload stack.

It creates:

- an isolated VPC and `/24` subnet for Cloud Run Direct VPC egress;
- one 1 GiB, highly available Redis instance with Redis AUTH, TLS server authentication, and 12-hour RDB snapshots;
- a Secret Manager Redis URL and CA bundle. The URL points `redis-py` at `/secrets/redis-ca/ca.pem` and keeps certificate verification enabled;
- one private zonal NFS Filestore share with 100 GiB and fixed 2,000 IOPS; and
- the Compute Engine, Cloud Filestore, Memorystore, Secret Manager, Cloud Run, and Vertex AI APIs.

The foundation uses direct peering for Redis and Filestore. It does not create Private Service Access because these resources do not require it in this design.

## Before preview or apply

Use Node 22 or newer. Install the pinned dependencies, then use a state backend approved for production. A local backend is only for a no-credential preview check.

```bash
npm ci
pulumi stack init production
pulumi config set gcp:project trustmerge
pulumi config set trustmerge-cloud-run-foundation:region us-central1
pulumi config set trustmerge-cloud-run-foundation:zone us-central1-a
pulumi preview
```

Use a Google Cloud identity that can enable the listed APIs and create VPC networks and subnets, Memorystore instances, Filestore instances, and Secret Manager secrets in `trustmerge`. It must also be allowed to read the Pulumi state backend. Confirm quota for Redis and Filestore before `pulumi up`.

Review the preview before running `pulumi up`. Resource protection guards the production network, data and secrets against deletion.

The only outputs are safe connection details: VPC/subnet names and IDs, Redis host and port, secret names and versions, and NFS address and share name. Pulumi does not export the Redis AUTH string, Redis URL, or CA contents.

The Cloud Run workload must mount the Redis CA secret at `/secrets/redis-ca/ca.pem`, read the Redis URL secret, and use a dedicated runtime identity with `roles/secretmanager.secretAccessor` on both secrets. This foundation does not create that identity or grant it access.

When Memorystore publishes a new CA, refresh the foundation stack to publish a new CA bundle version. Older versions remain readable while existing revisions still use them. Apply the workload stack with the new version before retiring the old one.
