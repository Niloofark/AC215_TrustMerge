#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Define some environment variables
export IMAGE_NAME="trustmerge-ingestion"
export BASE_DIR=$(pwd)
# The repo's data/ folder (two levels up from containers/ingestion)
export DATA_DIR=$(cd "$BASE_DIR/../.." && pwd)/data

# Build the image based on the Dockerfile
docker build -t $IMAGE_NAME -f Dockerfile .

# Run Container
# data/ is mounted at /data (the data is never copied into the image); data/raw is read-only inside it
# GCP key for Gemini (team guide section 9): set GOOGLE_APPLICATION_CREDENTIALS on your machine to the key's path
# (kept outside the repo); it's mounted read-only and only needed when test_cli.py calls Gemini
# (works with sh as well as bash; the key's path must not contain spaces)
GCP_KEY_ARGS=""
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
  GCP_KEY_ARGS="-v $GOOGLE_APPLICATION_CREDENTIALS:/secrets/gcp-key.json:ro -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/gcp-key.json"
fi

docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$DATA_DIR":/data \
-v "$DATA_DIR/raw":/data/raw:ro \
$GCP_KEY_ARGS \
$IMAGE_NAME
