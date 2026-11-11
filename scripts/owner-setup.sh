#!/bin/bash
# One-time setup for the Agent Platform (Vertex AI) pipelines and for the review app's service account, run by a
# project owner. Run once in Cloud Shell as a project owner; safe to rerun: every step either creates
# something that is missing or adds a role binding that may already be there.
#
# It turns on the services; creates the pipelines' account tm-train and the review app's account tm-app; gives
# tm-train and the team's deploy account the roles the pipelines need; lets the deploy account act as both
# (roles/iam.serviceAccountUser: scripts/deploy.sh starts pipeline runs as tm-train and deploys the app as tm-app);
# lets tm-train read the W&B key; creates the API's key (the secret trustmerge-api-key, a random value that is never
# shown) and lets the API (tm-run), the review app (tm-app) and the deploy account read it; and sets the 30-day rule
# for upload runs. tm-app, which runs the public review app (scripts/deploy.sh app), gets no project or bucket role:
# the app holds no data, and must not be able to read the data bucket the way the API's account (tm-run) does. Its
# only access is that one secret, because the app's nginx adds the API key to every call it forwards.
#
#   bash scripts/owner-setup.sh
#   NILOOFAR_EMAIL=<her Google account> bash scripts/owner-setup.sh   # also lets her add the W&B key
#   WITH_API_UPLOADS=1 bash scripts/owner-setup.sh   # once the API starts upload runs itself (not yet)
#
# Without WITH_API_UPLOADS, the API's account (tm-run) gets nothing here. With it, tm-run may start pipeline runs
# as tm-train, and tm-train can write both buckets and read the W&B key, so the conditional write grant on
# pipeline/ is not the real limit on what a compromised API could do: grant it only when the API needs it.
#
# Nothing secret is read or printed: the W&B key is added to Secret Manager by its owner, and the API key is
# generated here and piped straight into its secret.
set -euo pipefail

PROJECT=trustmerge
REGION=us-central1
DATA_BUCKET=gs://trustmerge-data
MODELS_BUCKET=gs://trustmerge-models
REPOSITORY=trustmerge
SECRET=wandb-api-key
API_KEY_SECRET=trustmerge-api-key                        # the API's key (X-API-Key), read by the API and the review app
TRAIN_SA=tm-train@$PROJECT.iam.gserviceaccount.com       # runs both pipelines and the training job
RUN_SA=tm-run@$PROJECT.iam.gserviceaccount.com           # runs the API on Cloud Run
APP_SA=tm-app@$PROJECT.iam.gserviceaccount.com           # runs the review app on Cloud Run; no project roles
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
project_role "serviceAccount:$DEPLOYER" roles/aiplatform.user     # start runs from the terminal

echo "== data bucket"
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.objectAdmin --format='value(etag)' >/dev/null
gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$TRAIN_SA" \
    --role=roles/storage.legacyBucketReader --format='value(etag)' >/dev/null
echo "  tm-train: objectAdmin, legacyBucketReader"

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
for member in "serviceAccount:$DEPLOYER" "serviceAccount:$TRAIN_SA"; do
    gcloud iam service-accounts add-iam-policy-binding "$TRAIN_SA" --project "$PROJECT" \
        --member="$member" --role=roles/iam.serviceAccountUser --format='value(etag)' >/dev/null
    echo "  serviceAccountUser on tm-train -> $member"
done

echo "== service account tm-app (the review app on Cloud Run)"
if ! gcloud iam service-accounts describe "$APP_SA" --project "$PROJECT" >/dev/null 2>&1; then
    gcloud iam service-accounts create tm-app --project "$PROJECT" \
        --display-name="TrustMerge review app on Cloud Run"
fi
# No project or bucket role for tm-app: its only binding on the account itself lets the deploy account run the app's
# Cloud Run service as it (its one secret, the API key, is granted below).
gcloud iam service-accounts add-iam-policy-binding "$APP_SA" --project "$PROJECT" \
    --member="serviceAccount:$DEPLOYER" --role=roles/iam.serviceAccountUser --format='value(etag)' >/dev/null
echo "  tm-app: no project or bucket roles; serviceAccountUser on tm-app -> $DEPLOYER"

if [ "${WITH_API_UPLOADS:-}" = 1 ]; then
    echo "== the API starts upload runs (tm-run)"
    project_role "serviceAccount:$RUN_SA" roles/aiplatform.user   # start pipeline runs, call Gemini
    gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$RUN_SA" \
        --role=roles/storage.legacyBucketReader --format='value(etag)' >/dev/null
    # The API writes only the pipeline work folders (pipeline/<run_id>/); it keeps reading the rest through its mount
    gcloud storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$RUN_SA" \
        --role=roles/storage.objectUser \
        --condition='expression=resource.name.startsWith("projects/_/buckets/trustmerge-data/objects/pipeline/"),title=api-writes-pipeline-folders' \
        --format='value(etag)' >/dev/null
    gcloud iam service-accounts add-iam-policy-binding "$TRAIN_SA" --project "$PROJECT" \
        --member="serviceAccount:$RUN_SA" --role=roles/iam.serviceAccountUser --format='value(etag)' >/dev/null
    echo "  tm-run: aiplatform.user, legacyBucketReader, objectUser on pipeline/, serviceAccountUser on tm-train"
fi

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

echo "== API key secret"
if ! gcloud secrets describe "$API_KEY_SECRET" --project "$PROJECT" >/dev/null 2>&1; then
    # The key is made here and goes straight from the pipe into the secret: it is never printed, put in a file or
    # on a command line. Letters and digits only (base64 without + / =), which nginx accepts in its configuration.
    head -c 32 /dev/urandom | base64 | tr -d '\n/+=' | gcloud secrets create "$API_KEY_SECRET" --project "$PROJECT" \
        --replication-policy=automatic --data-file=-
    echo "  created $API_KEY_SECRET with a random key"
else
    echo "  $API_KEY_SECRET exists; its key is unchanged (to rotate it, see the README)"
fi
# The API (TM_API_KEY) and the review app's nginx (API_KEY) get it from Cloud Run, which reads it as their accounts;
# the deploy account reads it for scripts/deploy.sh smoke and api-key. Only this secret, not the others.
for member in "serviceAccount:$RUN_SA" "serviceAccount:$APP_SA" "serviceAccount:$DEPLOYER"; do
    gcloud secrets add-iam-policy-binding "$API_KEY_SECRET" --project "$PROJECT" --member="$member" \
        --role=roles/secretmanager.secretAccessor --format='value(etag)' >/dev/null
    echo "  secretAccessor on $API_KEY_SECRET -> $member"
done
# scripts/deploy.sh finds the secret's latest version before it builds, with `gcloud secrets versions describe latest`
# (secretmanager.versions.get): that stops the deploy when the secret is missing and gives the version number that both
# services are deployed with. The accessor role does not allow it (it only reads the value). The viewer role shows
# the secret and its versions (names, states), not the value.
gcloud secrets add-iam-policy-binding "$API_KEY_SECRET" --project "$PROJECT" --member="serviceAccount:$DEPLOYER" \
    --role=roles/secretmanager.viewer --format='value(etag)' >/dev/null
echo "  secretmanager.viewer on $API_KEY_SECRET -> $DEPLOYER (metadata only)"
gcloud secrets versions list "$API_KEY_SECRET" --project "$PROJECT" --format='table(name,state,createTime)'

echo "== 30-day rule for upload runs"
current=$(gcloud storage buckets describe "$DATA_BUCKET" --format='json(lifecycle_config)')
echo "$current"
if [[ "$current" == *upload-* ]]; then
    # Already set, perhaps merged by hand with other rules: rewriting it would drop those
    echo "  the bucket already has the upload rule"
elif [[ "$current" == *'"rule"'* ]]; then
    echo "The bucket has other lifecycle rules: merge them by hand" >&2
    exit 1
else
    # A real file: gcloud in Cloud Shell cannot read a <(...) pipe
    rule_file="$(mktemp)"
    trap 'rm -f "$rule_file"' EXIT
    printf '%s' "$LIFECYCLE" > "$rule_file"
    gcloud storage buckets update "$DATA_BUCKET" --lifecycle-file="$rule_file"
fi

echo "owner setup done"
