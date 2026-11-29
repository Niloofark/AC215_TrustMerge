#!/bin/bash
# Run the project's checks, the same ones CI runs, inside each part's development
# container (containers/<part>/docker-shell.sh). Runs from any folder and needs only Docker.
# Stops at the first failing check.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh check.sh`
set -eo pipefail

ALL_PARTS="ingestion matching fusion evaluation ml-workflow api frontend compose"
# Minimum line coverage, in percent, of each Python part's code (Milestone 4 asks for at least 50).
COVERAGE_FLOOR=50

usage() {
    cat >&2 <<EOF
Usage: scripts/check.sh [part ...]
  With no parts, checks all of them: $ALL_PARTS
  Python parts: uv.lock is current, then the tests (the API also runs Ruff lint and format checks).
  frontend: unit tests, type check and build, generated API types match openapi.json, and nginx accepts the
            configuration the runtime image renders (it builds that image once and removes it afterwards).
  compose: docker-compose.yml parses with and without the batch profiles.
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Build the review app's runtime image and run `nginx -t` in it. The image's start-up script renders
# containers/frontend/nginx.conf.template with the environment first, so this catches what the unit tests, which only
# read the template, cannot: a placeholder the script does not fill in, a directive nginx does not know, or a mistake
# introduced by the substitution itself. The values are only stand-ins (nginx -t does not call the API). The image has a
# tag of its own, never the dev shell's, and is removed whether or not the check passes. Needs Docker, as every check here.
check_nginx_config() {
    local image="trustmerge-frontend:nginx-check-$$" status=0
    docker build --target runtime -t "$image" containers/frontend >&2 || status=$?
    if [ "$status" -eq 0 ] && ! docker run --rm -e API_KEY=check -e API_UPSTREAM=https://example.com "$image" nginx -t >&2; then
        echo "nginx rejects the configuration rendered from containers/frontend/nginx.conf.template" >&2
        status=1
    fi
    docker rmi "$image" >/dev/null 2>&1 || true
    return "$status"
}

check() {
    echo "== $1" >&2
    case "$1" in
        ingestion | matching | fusion | evaluation | ml-workflow | api)
            # Coverage of the part's own code; the scripts-only parts measure their folder (tests are omitted in
            # each pyproject.toml). report.xml (JUnit) and coverage.xml land in containers/<part>/ for CI to upload.
            local cov=.
            case "$1" in
                api) cov=trustmerge_api ;;
                fusion) cov=fusion_engine ;;
                evaluation) cov=trustmerge_eval ;;
            esac
            "containers/$1/docker-shell.sh" bash -c "uv lock --check && ruff check . && ruff format --check . && \
                pytest -q --cov=$cov --cov-report=term-missing --cov-report=xml --junitxml=report.xml \
                --cov-fail-under=$COVERAGE_FLOOR" ;;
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
                }'
            check_nginx_config ;;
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
