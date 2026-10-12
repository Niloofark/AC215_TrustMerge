#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Define some environment variables
export IMAGE_NAME="trustmerge-ingestion"
export BASE_DIR=$(pwd)

# Build the image based on the Dockerfile
docker build -t $IMAGE_NAME -f Dockerfile .

# Run Container
# src/companies is mounted read-only (the data is never copied into the image)
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$BASE_DIR/src/companies":/companies:ro \
-v "$BASE_DIR/output":/output \
$IMAGE_NAME
