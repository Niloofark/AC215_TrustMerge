#!/bin/bash
# Refresh the frontend's copy of the API contract (containers/frontend/openapi.json) and the TypeScript types
# generated from it (src/api/schema.d.ts), after API contract changes. Runs from any folder and uses the API
# and frontend development containers, so it needs only Docker.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh openapi.sh`
set -eo pipefail

if [ "$#" -gt 0 ]; then
    echo "Usage: scripts/openapi.sh   (no options) refresh containers/frontend/openapi.json and src/api/schema.d.ts" >&2
    case "$1" in -h | --help) exit 0 ;; *) exit 2 ;; esac
fi

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Written to a temporary file first, so a failure leaves the committed openapi.json untouched.
spec="$(mktemp)"
trap 'rm -f "$spec"' EXIT
containers/api/docker-shell.sh python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > "$spec"
cp "$spec" containers/frontend/openapi.json
containers/frontend/docker-shell.sh npm run gen:api
