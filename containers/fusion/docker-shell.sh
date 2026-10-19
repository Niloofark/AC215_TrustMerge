#!/bin/bash
# Build the fusion image and open a shell in it with the repo's data/ mounted at /data.
#   ./docker-shell.sh                  interactive shell
#   ./docker-shell.sh fusion-run ...   run one command
set -e  # stop on the first error
export IMAGE_NAME="trustmerge-fusion"
export BASE_DIR=$(cd "$(dirname "$0")" && pwd)          # this folder (containers/fusion)
export DATA_DIR=$(cd "$BASE_DIR/../../data" && pwd)     # repo-level data/ folder

# amd64 to match the course VM (emulated, so slower, on Apple Silicon)
docker build -t "$IMAGE_NAME" --platform=linux/amd64 -f "$BASE_DIR/Dockerfile" "$BASE_DIR"

# No arguments -> open bash; otherwise pass the arguments to the entrypoint.
ARGS=("$@"); [ ${#ARGS[@]} -eq 0 ] && ARGS=(bash)
# --rm: delete the container on exit; -it: interactive terminal;
# GIT_SHA: current commit, recorded in each run's manifest.json
docker run --rm -it \
  -v "$DATA_DIR":/data \
  -e GIT_SHA="$(git -C "$BASE_DIR" rev-parse HEAD 2>/dev/null || echo unknown)" \
  "$IMAGE_NAME" "${ARGS[@]}"
