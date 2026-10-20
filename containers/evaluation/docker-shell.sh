#!/bin/bash
# Build the evaluation image and open a shell in it with the repo's data/ mounted at /data.
#   ./docker-shell.sh                 interactive shell
#   ./docker-shell.sh tm-eval ...     run one command
set -e  # stop on the first error
export IMAGE_NAME="trustmerge-evaluation"
export BASE_DIR=$(cd "$(dirname "$0")" && pwd)          # this folder (containers/evaluation)
export DATA_DIR=$(cd "$BASE_DIR/../../data" && pwd)     # repo-level data/ folder

# amd64 to match the course VM (emulated, so slower, on Apple Silicon)
docker build -t "$IMAGE_NAME" --platform=linux/amd64 -f "$BASE_DIR/Dockerfile" "$BASE_DIR"

ARGS=("$@"); [ ${#ARGS[@]} -eq 0 ] && ARGS=(bash)
# data/ read-write (results go to /data/eval); data/raw read-only (benchmark inputs and gold)
docker run --rm -it \
  -v "$DATA_DIR":/data \
  -v "$DATA_DIR/raw":/data/raw:ro \
  -e GIT_SHA="$(git -C "$BASE_DIR" rev-parse HEAD 2>/dev/null || echo unknown)" \
  "$IMAGE_NAME" "${ARGS[@]}"
