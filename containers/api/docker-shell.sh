#!/bin/bash
# Build the API dev image and run it with the repo mounted at /repo, starting in /repo/containers/api.
# This folder is also at /app (the installed package points there) and the repo's data/ folder at /data.
# data/raw and the repo's .git and .githooks are read-only in the container.
# No arguments: open a dev shell (run `uvicorn_server` there for hot reload on http://localhost:9000).
# Arguments: run them as a one-off command instead, e.g. `./docker-shell.sh pytest`.
# Works from any folder. PLATFORM=linux/amd64 builds for Intel on an ARM machine (emulated, so slower).
# To connect an editor to the shell, see "Develop inside a container" in the root README.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh docker-shell.sh`
set -eo pipefail

BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"               # this folder (containers/api)
REPO_DIR="$(cd "$BASE_DIR/../.." && pwd)"
IMAGE_NAME="trustmerge-api:dev"
NETWORK="trustmerge-dev"

BUILD_ARGS=(--target dev)
# On Linux, build with your user ID so files created in the container belong to you (Docker Desktop on
# macOS maps ownership itself; as root, the image default is kept).
if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then BUILD_ARGS+=(--build-arg APP_UID="$(id -u)"); fi
PLATFORM_ARGS=()
if [ -n "$PLATFORM" ]; then PLATFORM_ARGS=(--platform "$PLATFORM"); fi

# Build output goes to stderr, so only the container's output reaches stdout.
docker build "${PLATFORM_ARGS[@]}" "${BUILD_ARGS[@]}" -t "$IMAGE_NAME" "$BASE_DIR" >&2
# Dev containers share this network, so the frontend's dev server reaches the API shell by name.
docker network create "$NETWORK" >/dev/null 2>&1 || docker network inspect "$NETWORK" >/dev/null

# The whole repo is mounted because tests read files outside this folder (the frontend's openapi.json).
RUN_ARGS=(--rm "${PLATFORM_ARGS[@]}" --network "$NETWORK"
    -v "$REPO_DIR":/repo
    -v "$BASE_DIR":/app
    -v "$REPO_DIR/data":/data
    -v "$REPO_DIR/data/raw":/data/raw:ro
    -w /repo/containers/api
    -e DEV=1)
# Read-only in the container: the source data, and Git's settings and hooks, which run on your computer.
for path in data/raw .git .githooks; do
    if [ -e "$REPO_DIR/$path" ]; then RUN_ARGS+=(-v "$REPO_DIR/$path:/repo/$path:ro"); fi
done
if [ -t 0 ] && [ -t 1 ]; then RUN_ARGS+=(-it); fi  # no terminal in CI or when output is redirected
# Only the shell gets the fixed name (to attach an editor) and the port, so one-off commands
# still run while the shell or the Compose app is running.
if [ "$#" -eq 0 ]; then
    RUN_ARGS+=(--name trustmerge-api-dev -p 127.0.0.1:9000:9000)
fi

docker run "${RUN_ARGS[@]}" "$IMAGE_NAME" "$@"
