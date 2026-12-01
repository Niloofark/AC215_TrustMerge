#!/bin/bash
set -eo pipefail
BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"
BUILD_ARGS=(--target dev)
# Match the checkout owner so the container can write pytest reports on Linux CI.
if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then
    BUILD_ARGS+=(--build-arg APP_UID="$(id -u)")
fi
docker build "${BUILD_ARGS[@]}" -t trustmerge-mcp:dev "$BASE_DIR" >&2
docker run --rm -v "$BASE_DIR":/app -w /app trustmerge-mcp:dev "$@"
