#!/bin/bash
# One-time setup for the Agent Platform (Vertex AI) pipelines, run by a project owner.
# Run once in Cloud Shell as a project owner; safe to rerun: every step either creates
# something that is missing or adds a role binding that may already be there.
#
#   bash scripts/owner-setup.sh
#   NILOOFAR_EMAIL=<her Google account> bash scripts/owner-setup.sh   # also lets her add the W&B key
#
# Nothing secret is read or printed: the W&B key is added to Secret Manager by its owner.
set -euo pipefail

PROJECT=trustmerge
REGION=us-central1
DATA_BUCKET=gs://trustmerge-data
MODELS_BUCKET=gs://trustmerge-models
REPOSITORY=trustmerge
SECRET=wandb-api-key
TRAIN_SA=tm-train@$PROJECT.iam.gserviceaccount.com       # runs both pipelines and the training job
RUN_SA=tm-run@$PROJECT.iam.gserviceaccount.com           # runs the API on Cloud Run
DEPLOYER=trustmerge-service-account@$PROJECT.iam.gserviceaccount.com   # the team's account in scripts/deploy.sh

# Bucket rule: runs and work folders of upload runs (run IDs start with "upload-") are deleted after 30 days.
LIFECYCLE='{"rule":[{"action":{"type":"Delete"},"condition":{"age":30,"matchesPrefix":["runs/upload-","pipeline/upload-"]}}]}'

echo "== services"
gcloud services enable aiplatform.googleapis.com secretmanager.googleapis.com iam.googleapis.com \
    cloudresourcemanager.googleapis.com --project "$PROJECT"

echo "== service account tm-train"
if ! gcloud iam service-accounts describe "$TRAIN_SA" --project "$PROJECT" >/dev/null 2>&1; then
    gcloud iam service-accounts create tm-train --project "$PROJECT" \
        --display-name="TrustMerge pipelines and training on Agent Platform"
fi

echo "== project roles"
project_role() {   # member role
    gcloud projects add-iam-policy-binding "$PROJECT" --member="$1" --role="$2" --condition=None \
        --format='value(etag)' >/dev/null
    echo "  $2 -> $1"
}
project_role "serviceAccount:$TRAIN_SA" roles/aiplatform.user     # run pipeline steps and custom training jobs
project_role "serviceAccount:$TRAIN_SA" roles/logging.logWriter   # step and job logs
project_role "serviceAccount:$RUN_SA" roles/aiplatform.user       # the API starts upload runs and calls Gemini
project_role "serviceAccount:$DEPLOYER" roles/aiplatform.user     # start runs from the terminal

echo "== data bucket"
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.objectAdmin --format='value(etag)' >/dev/null
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.legacyBucketReader --format='value(etag)' >/dev/null
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$RUN_SA" \
    --role=roles/storage.legacyBucketReader --format='value(etag)' >/dev/null
# The API writes only the pipeline work folders (pipeline/<run_id>/); it keeps reading the rest through its mount.
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$RUN_SA" \
    --role=roles/storage.objectUser \
    --condition='expression=resource.name.startsWith("projects/_/buckets/trustmerge-data/objects/pipeline/"),title=api-writes-pipeline-folders' \
    --format='value(etag)' >/dev/null
echo "  tm-train: objectAdmin, legacyBucketReader; tm-run: legacyBucketReader, objectUser on pipeline/"

echo "== models bucket"
gcloud storage buckets add-iam-policy-binding "$MODELS_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.objectAdmin --format='value(etag)' >/dev/null
gcloud storage buckets add-iam-policy-binding "$MODELS_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.legacyBucketReader --format='value(etag)' >/dev/null
gcloud storage buckets add-iam-policy-binding "$MODELS_BUCKET" --member="serviceAccount:$DEPLOYER" \
    --role=roles/storage.objectViewer --format='value(etag)' >/dev/null
echo "  tm-train: objectAdmin, legacyBucketReader; deployer: objectViewer"

echo "== image repository"
gcloud artifacts repositories add-iam-policy-binding "$REPOSITORY" --location "$REGION" --project "$PROJECT" \
    --member="serviceAccount:$TRAIN_SA" --role=roles/artifactregistry.reader --format='value(etag)' >/dev/null
echo "  tm-train: artifactregistry.reader"

echo "== acting as tm-train"
for member in "serviceAccount:$RUN_SA" "serviceAccount:$DEPLOYER" "serviceAccount:$TRAIN_SA"; do
    gcloud iam service-accounts add-iam-policy-binding "$TRAIN_SA" --project "$PROJECT" \
        --member="$member" --role=roles/iam.serviceAccountUser --format='value(etag)' >/dev/null
    echo "  serviceAccountUser on tm-train -> $member"
done

echo "== W&B secret"
if ! gcloud secrets describe "$SECRET" --project "$PROJECT" >/dev/null 2>&1; then
    gcloud secrets create "$SECRET" --project "$PROJECT" --replication-policy=automatic
fi
gcloud secrets add-iam-policy-binding "$SECRET" --project "$PROJECT" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/secretmanager.secretAccessor --format='value(etag)' >/dev/null
echo "  tm-train: secretAccessor on $SECRET"
if [ -n "${NILOOFAR_EMAIL:-}" ]; then
    gcloud secrets add-iam-policy-binding "$SECRET" --project "$PROJECT" --member="user:$NILOOFAR_EMAIL" \
        --role=roles/secretmanager.secretVersionAdder --format='value(etag)' >/dev/null
    echo "  $NILOOFAR_EMAIL: secretVersionAdder on $SECRET"
fi
gcloud secrets versions list "$SECRET" --project "$PROJECT" --format='table(name,state,createTime)'

echo "== 30-day rule for upload runs"
current=$(gcloud storage buckets describe "$DATA_BUCKET" --format='json(lifecycle_config)')
echo "$current"
if [[ "$current" == *'"rule"'* && "$current" != *upload-* ]]; then
    echo "The bucket has other lifecycle rules: merge them by hand" >&2
    exit 1
fi
# A real file: gcloud in Cloud Shell cannot read a <(...) pipe
rule_file="$(mktemp)"
trap 'rm -f "$rule_file"' EXIT
printf '%s' "$LIFECYCLE" > "$rule_file"
gcloud storage buckets update "$DATA_BUCKET" --lifecycle-file="$rule_file"

echo "owner setup done"
