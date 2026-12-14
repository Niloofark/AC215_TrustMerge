#!/bin/bash
# Build the fusion dev image and run it with the repo mounted at /repo, starting in /repo/containers/fusion.
# This folder is also at /app (the installed package points there) and the repo's data/ folder at /data.
# data/raw is read-only in the container. The shell can commit, push and open pull requests; its home
# folder is the trustmerge-devhome Docker volume, shared by every part's shell, which keeps your logins.
# No arguments: open a shell. Arguments: run them as a one-off command, e.g.
#   ./docker-shell.sh fusion-run --method naive  |  ./docker-shell.sh pytest -q
# Works from any folder. PLATFORM=linux/amd64 builds for Intel, like the course VM (emulated, so slower, on ARM).
# To connect an editor to the shell, see "Develop inside a container" in the root README.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh docker-shell.sh`
set -eo pipefail

BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"               # this folder (containers/fusion)
REPO_DIR="$(cd "$BASE_DIR/../.." && pwd)"
IMAGE_NAME="trustmerge-fusion:dev"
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

# The commit recorded in run manifests, marked -dirty when the code differs from it, as in `scripts/pipeline.sh run`.
# It is read when the script starts, so a long-open shell keeps the value from that moment.
GIT_SHA="$(git -C "$REPO_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
if [ "$GIT_SHA" != unknown ] && [ -n "$(git -C "$REPO_DIR" status --porcelain -- . ':(exclude)data/runs.dvc' 2>/dev/null)" ]; then
    GIT_SHA="$GIT_SHA-dirty"
fi

# The whole repo is mounted because tests read data/raw and docs/shared_formats through their repo paths.
RUN_ARGS=(--rm "${PLATFORM_ARGS[@]}" --network "$NETWORK"
    -v "$REPO_DIR":/repo
    -v "$BASE_DIR":/app
    -v "$REPO_DIR/data":/data
    -v "$REPO_DIR/data/raw":/data/raw:ro
    -w /repo/containers/fusion
    -e GIT_SHA="$GIT_SHA")
# Read-only in the container: the source data.
if [ -e "$REPO_DIR/data/raw" ]; then RUN_ARGS+=(-v "$REPO_DIR/data/raw:/repo/data/raw:ro"); fi
# W&B experiment tracking (fusion-train --wandb), Jev (fusion-run --method jev) and the general-LLM comparison
# (--llm claude): only the WANDB_* settings, OPENROUTER_API_KEY, ANTHROPIC_API_KEY and TM_LLM_* from the repo's
# git-ignored .env are passed in, by name, so a key never appears on the command line. A value already set in your
# shell wins.
if [ -f "$REPO_DIR/.env" ]; then
    for name in WANDB_API_KEY WANDB_ENTITY WANDB_PROJECT WANDB_MODE OPENROUTER_API_KEY ANTHROPIC_API_KEY \
        TM_LLM_MODEL TM_LLM_USD_PER_M_IN TM_LLM_USD_PER_M_OUT; do
        if [ -z "${!name}" ]; then
            value="$(sed -n "s/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}$name=//p" "$REPO_DIR/.env" | tail -n 1 | tr -d '\r"'"'")"
            if [ -n "$value" ]; then export "$name=$value"; fi
        fi
        if [ -n "${!name}" ]; then RUN_ARGS+=(-e "$name"); fi
    done
fi
if [ -t 0 ] && [ -t 1 ]; then RUN_ARGS+=(-it); fi  # no terminal in CI or when output is redirected
# Only the shell gets the fixed name (to attach an editor), so one-off commands
# still run while the shell is open.
if [ "$#" -eq 0 ]; then
    RUN_ARGS+=(--name trustmerge-fusion-dev)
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
    set -- bash  # with no arguments the entrypoint would run the default pipeline step
fi

docker run "${RUN_ARGS[@]}" "$IMAGE_NAME" "$@"
