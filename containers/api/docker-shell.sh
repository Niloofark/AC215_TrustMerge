#!/bin/bash
# Build the API image and open a dev shell with the source and the repo's data/ folder mounted.
set -e

export IMAGE_NAME="trustmerge-api"
export BASE_DIR=$(pwd)
export DATA_DIR=$(cd ../../data && pwd)

docker build -t "$IMAGE_NAME" -f Dockerfile .
docker run --rm --name "$IMAGE_NAME" -ti \
    -v "$BASE_DIR/src":/app/src \
    -v "$BASE_DIR/tests":/app/tests \
    -v "$DATA_DIR":/data \
    -p 9000:9000 \
    -e DEV=1 \
    "$IMAGE_NAME"
