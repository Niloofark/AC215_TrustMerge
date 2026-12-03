#!/bin/bash
# Build the ingestion dev image and run it with the repo mounted at /repo, starting in /repo/containers/ingestion.
# This folder is also at /app (the image's code path) and the repo's data/ folder at /data.
# data/raw is read-only in the container. The shell can commit, push and open pull requests; its home
# folder is the trustmerge-devhome Docker volume, shared by every part's shell, which keeps your logins.
# No arguments: open a shell. Arguments run as a one-off command; a `.py` file or a Python option goes to
# Python, e.g.  ./docker-shell.sh cli.py  |  ./docker-shell.sh -m pytest -q  |  ./docker-shell.sh pytest -q
# Set GOOGLE_APPLICATION_CREDENTIALS to a GCP key file to mount it for Gemini schema matching.
# Works from any folder. PLATFORM=linux/amd64 builds for Intel on an ARM machine (emulated, so slower).
# To connect an editor to the shell, see "Develop inside a container" in the root README.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh docker-shell.sh`
set -eo pipefail

BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"               # this folder (containers/ingestion)
REPO_DIR="$(cd "$BASE_DIR/../.." && pwd)"
IMAGE_NAME="trustmerge-ingestion:dev"
NETWORK="trustmerge-dev"

BUILD_ARGS=(--target dev)
# On Linux, build with your user ID so files created in the container belong to you (Docker Desktop on
# macOS maps ownership itself; as root, the image default is kept).
if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then BUILD_ARGS+=(--build-arg APP_UID="$(id -u)"); fi
PLATFORM_ARGS=()
if [ -n "$PLATFORM" ]; then PLATFORM_ARGS=(--platform "$PLATFORM"); fi

# Build output goes to stderr, so only the container's output reaches stdout.
"$BASE_DIR/../../scripts/build-dev-image.sh" "$IMAGE_NAME" "${PLATFORM_ARGS[@]}" "${BUILD_ARGS[@]}" "$BASE_DIR"
# Dev containers share this network, so the frontend's dev server reaches the API shell by name.
docker network create "$NETWORK" >/dev/null 2>&1 || docker network inspect "$NETWORK" >/dev/null

# The whole repo is mounted because tests read data/raw and data/normalized through their repo paths.
RUN_ARGS=(--rm "${PLATFORM_ARGS[@]}" --network "$NETWORK"
    -v "$REPO_DIR":/repo
    -v "$BASE_DIR":/app
    -v "$REPO_DIR/data":/data
    -v "$REPO_DIR/data/raw":/data/raw:ro
    -w /repo/containers/ingestion)
# Read-only in the container: the source data.
if [ -e "$REPO_DIR/data/raw" ]; then RUN_ARGS+=(-v "$REPO_DIR/data/raw:/repo/data/raw:ro"); fi
# Gemini schema matching: mount the GCP key read-only. Checking first avoids Docker creating a folder at a
# missing path; the absolute path keeps a relative one from being read as a named volume.
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    if [ ! -f "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
        echo "GOOGLE_APPLICATION_CREDENTIALS is not a file: $GOOGLE_APPLICATION_CREDENTIALS" >&2
        exit 1
    fi
    KEY_FILE="$(CDPATH='' cd -- "$(dirname "$GOOGLE_APPLICATION_CREDENTIALS")" && pwd)/$(basename "$GOOGLE_APPLICATION_CREDENTIALS")"
    RUN_ARGS+=(-v "$KEY_FILE":/secrets/gcp-key.json:ro -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/gcp-key.json)
fi
if [ -t 0 ] && [ -t 1 ]; then RUN_ARGS+=(-it); fi  # no terminal in CI or when output is redirected
# Only the shell gets the fixed name (to attach an editor), so one-off commands
# still run while the shell is open.
if [ "$#" -eq 0 ]; then
    RUN_ARGS+=(--name trustmerge-ingestion-dev)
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
