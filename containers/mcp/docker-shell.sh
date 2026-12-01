#!/bin/bash
set -eo pipefail
BASE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"
docker build --target dev -t trustmerge-mcp:dev "$BASE_DIR" >&2
docker run --rm -v "$BASE_DIR":/app -w /app trustmerge-mcp:dev "$@"
