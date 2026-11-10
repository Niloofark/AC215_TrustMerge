#!/bin/bash
# Run the project's checks, the same ones CI and the pre-push hook run, inside each part's development
# container (containers/<part>/docker-shell.sh). Runs from any folder and needs only Docker.
# Stops at the first failing check.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh check.sh`
set -eo pipefail

ALL_PARTS="ingestion matching fusion evaluation ml-workflow api frontend compose"

usage() {
    cat >&2 <<EOF
Usage: scripts/check.sh [part ...]
  With no parts, checks all of them: $ALL_PARTS
  Python parts: uv.lock is current, then the tests (the API also runs Ruff lint and format checks).
  frontend: unit tests, type check and build, and generated API types match openapi.json.
  compose: docker-compose.yml parses with and without the batch profiles.
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

check() {
    echo "== $1" >&2
    case "$1" in
        ingestion | matching | fusion | evaluation | ml-workflow)
            "containers/$1/docker-shell.sh" bash -c "uv lock --check && pytest -q" ;;
        api)
            containers/api/docker-shell.sh bash -c \
                "uv lock --check && ruff check . && ruff format --check . && pytest --cov=trustmerge_api --cov-report=term-missing" ;;
        frontend)
            # The last step regenerates the API types into a temporary file and compares them.
            # Single quotes on purpose: the variables expand inside the container.
            # shellcheck disable=SC2016
            containers/frontend/docker-shell.sh bash -c '
                set -e
                npm test && npm run build && {
                    generated=$(mktemp)
                    trap "rm -f \"$generated\"" EXIT
                    npm exec --no -- openapi-typescript openapi.json --output "$generated" >/dev/null
                    if ! diff -u src/api/schema.d.ts "$generated"; then
                        echo "API types are stale. Run scripts/openapi.sh and commit openapi.json and src/api/schema.d.ts." >&2
                        exit 1
                    fi
                }' ;;
        compose)
            docker compose config -q
            docker compose --profile pipeline config -q
            docker compose --profile pipeline --profile matching --profile eval config -q ;;
        *)
            echo "Unknown part: $1" >&2
            usage
            exit 2 ;;
    esac
}

if [ "$#" -eq 0 ]; then
    # Word splitting is intended: ALL_PARTS is a space-separated list.
    # shellcheck disable=SC2086
    set -- $ALL_PARTS
fi
for part in "$@"; do
    case "$part" in -h | --help) usage; exit 0 ;; esac
done
for part in "$@"; do
    check "$part"
done
echo "All checks passed: $*" >&2
