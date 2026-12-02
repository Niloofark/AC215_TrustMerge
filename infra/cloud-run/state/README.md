# TrustMerge Pulumi state

This stack creates the private, versioned state bucket in `us-central1` and its encryption key in the TrustMerge project. Cloud Storage uses the key to encrypt objects. Pulumi uses the same key to encrypt secret values in checkpoints. The demo upload expiry applies to a separate data store. Keep this state and the key versions needed to decrypt it after the demo ends.

Keep all checkpoint versions for recovery. Rotate the KMS key manually so the operator can check recovery against older versions after each rotation.

Stack operators need access to the bucket and permission to encrypt and decrypt with the key. The four demo users need only application access. The stack grants the project's Cloud Storage service agent access to the key. It makes no user grants. The project already uses Cloud Storage and its service agent exists.

## Preview

Run from this directory with the TrustMerge deployment identity. Use a private local directory outside the repository, a password-manager passphrase and one operator for the migration. Keep the same stack name on both backends. Reserve the bucket and key names for this stack. If they already exist, identify their owner before applying.

```bash
umask 077
mkdir -p "$HOME/.local/state/trustmerge/bootstrap"
export PULUMI_BACKEND_URL="file://$HOME/.local/state/trustmerge/bootstrap"
pulumi stack init production --secrets-provider passphrase
pulumi preview --stack production
```

For an existing local bootstrap, select its stack. Inspect the preview for a regional state bucket, KMS API, key ring, key and a grant on that key. A fresh preview also lists the Pulumi stack and its GCP provider.

## Bootstrap and migrate after release approval

1. Run `pulumi up --stack production` on the local backend. If Google reports a temporary IAM propagation error when creating the bucket, wait for the key grant and repeat the update against this same backend.
2. With the source stack still selected, run the following from the same shell. Keep the recovery directory private. Preserve the original passphrase, both exports and the corresponding stack settings in the team's restricted recovery storage.

   ```bash
   recovery="$HOME/.local/state/trustmerge/recovery"
   mkdir -p "$recovery"
   backend=$(pulumi stack output backend --stack production)
   kms=$(pulumi stack output secretsProvider --stack production)
   pulumi stack export --stack production --file "$recovery/before-kms.json"
   cp Pulumi.production.yaml "$recovery/before-kms.yaml"
   pulumi stack change-secrets-provider "$kms" --stack production
   pulumi stack export --stack production --file "$recovery/production.json"
   cp Pulumi.production.yaml "$recovery/production.yaml"
   ```

3. Freeze writes to the local backend. Start the destination stack from a separate working copy of this project, using the same shell and operator identity. If the destination stack already exists, inspect it before importing. Importing replaces its checkpoint.

   ```bash
   cd /path/to/second-checkout/infra/cloud-run/state
   export PULUMI_BACKEND_URL="$backend"
   pulumi stack init production --secrets-provider "$kms"
   pulumi stack import --stack production --file "$recovery/production.json"
   cp "$recovery/production.yaml" Pulumi.production.yaml
   pulumi preview --stack production --refresh --expect-no-changes
   pulumi stack output --stack production backend
   ```

4. Confirm the output is `gs://trustmerge-pulumi-state-587577989771`. Check that the destination stack uses the expected KMS provider and that its current snapshot includes the same resource IDs as the export. After verification, the bucket holds the authoritative checkpoint. Keep the local copy only for recovery. Use the GCS backend and KMS provider for subsequent on-demand stacks. Never apply both copies of the bootstrap.

If an import or preview fails, keep both checkpoints. Inspect the project, stack name, login backend and KMS permissions before retrying. Do not destroy either copy to recover state.
