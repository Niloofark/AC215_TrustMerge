#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Define some environment variables
export IMAGE_NAME="trustmerge-matching"
export BASE_DIR=$(pwd)
# The repo's data/ folder (two levels up from containers/matching)
export DATA_DIR=$(cd "$BASE_DIR/../.." && pwd)/data

# Build the image based on the Dockerfile
docker build -t $IMAGE_NAME -f Dockerfile .

# Run Container
# data/ is mounted at /data (the data is never copied into the image); data/raw is read-only inside it.
# cli.py reads data/normalized and writes data/matching
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$DATA_DIR":/data \
-v "$DATA_DIR/raw":/data/raw:ro \
$IMAGE_NAME
