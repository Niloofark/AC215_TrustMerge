#!/bin/bash
# Build the ML workflow image and run it with the repo mounted at /repo, starting in /repo/containers/ml-workflow.
# No arguments: open a shell. Arguments run as a one-off command, e.g.
#   ./docker-shell.sh python cli.py --training_pipeline      ./docker-shell.sh pytest -q
# With GOOGLE_APPLICATION_CREDENTIALS set to a service-account key (outside the repo), the key is mounted
# read-only and gcloud and the Vertex AI SDK sign in with it; it is never copied into the image or printed.
# IMAGE_TAG names the team's images the pipelines run (default: the commit, -dirty when containers/ differ).
# TM_ML_WORKFLOW_IMAGE overrides the local image name (default trustmerge-ml-workflow:dev).
# Works from any folder. PLATFORM=linux/amd64 builds for Intel on an ARM machine (emulated, so slower).
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh docker-shell.sh`
set -eo pipefail

# A relative key path is relative to where the script was started; make it absolute before Docker reads it.
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -f "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    GOOGLE_APPLICATION_CREDENTIALS="$(CDPATH='' cd -- "$(dirname -- "$GOOGLE_APPLICATION_CREDENTIALS")" && pwd)/$(basename -- "$GOOGLE_APPLICATION_CREDENTIALS")"
fi

BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"               # this folder (containers/ml-workflow)
REPO_DIR="$(cd "$BASE_DIR/../.." && pwd)"
IMAGE_NAME="${TM_ML_WORKFLOW_IMAGE:-trustmerge-ml-workflow:dev}"

export GCP_PROJECT="${GCP_PROJECT:-trustmerge}"
export GCS_BUCKET_NAME="${GCS_BUCKET_NAME:-trustmerge-data}"
export GCS_SERVICE_ACCOUNT="${GCS_SERVICE_ACCOUNT:-tm-train@trustmerge.iam.gserviceaccount.com}"
export GCP_REGION="${GCP_REGION:-us-central1}"
if [ -z "$IMAGE_TAG" ]; then
    # Same rule as image_tag in scripts/deploy.sh
    IMAGE_TAG="$(git -C "$REPO_DIR" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)"
    if [ -n "$(git -C "$REPO_DIR" status --porcelain -- containers/api containers/ingestion containers/matching \
            containers/fusion containers/ml-workflow 2>/dev/null)" ]; then
        IMAGE_TAG="$IMAGE_TAG-dirty"
    fi
fi

BUILD_ARGS=()
# On Linux, build with your user ID so files created in the container belong to you.
if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then BUILD_ARGS+=(--build-arg APP_UID="$(id -u)"); fi
PLATFORM_ARGS=()
if [ -n "$PLATFORM" ]; then PLATFORM_ARGS=(--platform "$PLATFORM"); fi

# Build output goes to stderr, so only the container's output reaches stdout.
"$BASE_DIR/../../scripts/build-dev-image.sh" "$IMAGE_NAME" "${PLATFORM_ARGS[@]}" "${BUILD_ARGS[@]}" "$BASE_DIR"

RUN_ARGS=(--rm "${PLATFORM_ARGS[@]}"
    -v "$REPO_DIR":/repo
    -w /repo/containers/ml-workflow
    -e GCP_PROJECT -e GCS_BUCKET_NAME -e GCS_SERVICE_ACCOUNT -e GCP_REGION
    -e IMAGE_TAG="$IMAGE_TAG")
# Read-only in the container: the source data, and Git's settings and hooks, which run on your computer.
for path in data/raw .git .githooks; do
    if [ -e "$REPO_DIR/$path" ]; then RUN_ARGS+=(-v "$REPO_DIR/$path:/repo/$path:ro"); fi
done
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -r "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    RUN_ARGS+=(-v "$GOOGLE_APPLICATION_CREDENTIALS":/secrets/gcp-key.json:ro
        -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/gcp-key.json)
fi
if [ -t 0 ] && [ -t 1 ]; then RUN_ARGS+=(-it); fi  # no terminal in CI or when output is redirected

docker run "${RUN_ARGS[@]}" "$IMAGE_NAME" "$@"
