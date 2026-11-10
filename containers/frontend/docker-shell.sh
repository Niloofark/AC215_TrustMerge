#!/bin/bash
# Build the frontend dev image (Node 22) and run it with the repo mounted at /repo, starting in
# /repo/containers/frontend. data/raw is read-only in the container. The shell can commit, push and open pull
# requests; its home folder is the trustmerge-devhome Docker volume, shared by every part's shell, which keeps
# your logins.
# No arguments: open a shell; start the dev server there with `npm run dev -- --host` (http://localhost:5173).
# The dev server forwards /api to the API dev shell (containers/api/docker-shell.sh, then `uvicorn_server`).
# Arguments: run them as a one-off command instead, e.g. `./docker-shell.sh npm test`.
# Works from any folder. PLATFORM=linux/amd64 builds for Intel on an ARM machine (emulated, so slower).
# To connect an editor to the shell, see "Develop inside a container" in the root README.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh docker-shell.sh`
set -eo pipefail

BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"               # this folder (containers/frontend)
REPO_DIR="$(cd "$BASE_DIR/../.." && pwd)"
IMAGE_NAME="trustmerge-frontend:dev"
NETWORK="trustmerge-dev"

BUILD_ARGS=(--target dev)
# On Linux, build with your user ID so files created in the container belong to you (Docker Desktop on
# macOS maps ownership itself; as root, the image default is kept).
if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then BUILD_ARGS+=(--build-arg APP_UID="$(id -u)"); fi
PLATFORM_ARGS=()
if [ -n "$PLATFORM" ]; then PLATFORM_ARGS=(--platform "$PLATFORM"); fi

# Build output goes to stderr, so only the container's output reaches stdout.
docker build "${PLATFORM_ARGS[@]}" "${BUILD_ARGS[@]}" -t "$IMAGE_NAME" "$BASE_DIR" >&2
# Dev containers share this network, so this dev server reaches the API shell as trustmerge-api-dev.
docker network create "$NETWORK" >/dev/null 2>&1 || docker network inspect "$NETWORK" >/dev/null

# The node_modules volume below gets a fresh copy of the image's Linux packages each run and hides any
# node_modules installed on your computer (built for its OS); --rm removes it afterwards. Creating the
# folder first keeps Docker from creating it as root, which would block a later `npm ci` on your computer.
mkdir -p "$BASE_DIR/node_modules"
RUN_ARGS=(--rm "${PLATFORM_ARGS[@]}" --network "$NETWORK"
    -v "$REPO_DIR":/repo
    -v /repo/containers/frontend/node_modules
    -w /repo/containers/frontend
    -e VITE_API_PROXY=http://trustmerge-api-dev:9000)
# Read-only in the container: the source data.
if [ -e "$REPO_DIR/data/raw" ]; then RUN_ARGS+=(-v "$REPO_DIR/data/raw:/repo/data/raw:ro"); fi
if [ -t 0 ] && [ -t 1 ]; then RUN_ARGS+=(-it); fi  # no terminal in CI or when output is redirected
# Only the shell gets the fixed name (to attach an editor) and the port, so one-off commands
# still run while the shell is open.
if [ "$#" -eq 0 ]; then
    RUN_ARGS+=(--name trustmerge-frontend-dev -p 127.0.0.1:5173:5173)
    # The shell's home folder is the trustmerge-devhome volume, shared by every part's shell, so your GitHub and
    # Claude Code logins and Git settings are kept. Shells built with PLATFORM get their own volume, because the
    # programs kept there, such as VS Code's server, are built for one processor type. Commits use the Git name
    # and email set on your computer.
    DEVHOME_VOLUME=trustmerge-devhome
    if [ -n "$PLATFORM" ]; then DEVHOME_VOLUME="trustmerge-devhome-${PLATFORM//\//-}"; fi
    RUN_ARGS+=(-v "$DEVHOME_VOLUME":/devhome -e HOME=/devhome)
    GIT_NAME="$(git -C "$REPO_DIR" config user.name 2>/dev/null || true)"
    GIT_EMAIL="$(git -C "$REPO_DIR" config user.email 2>/dev/null || true)"
    if [ -n "$GIT_NAME" ]; then RUN_ARGS+=(-e GIT_AUTHOR_NAME="$GIT_NAME" -e GIT_COMMITTER_NAME="$GIT_NAME"); fi
    if [ -n "$GIT_EMAIL" ]; then RUN_ARGS+=(-e GIT_AUTHOR_EMAIL="$GIT_EMAIL" -e GIT_COMMITTER_EMAIL="$GIT_EMAIL"); fi
fi

docker run "${RUN_ARGS[@]}" "$IMAGE_NAME" "$@"
