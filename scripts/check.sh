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
  Python parts: uv.lock is current, Ruff lint and format checks, then pytest with coverage
            (fails under ${COVERAGE_FLOOR}%; writes report.xml and coverage.xml in containers/<part>/).
  frontend: ESLint, unit tests (writes containers/frontend/report.xml), type check and build, generated API types match openapi.json, and nginx accepts
            the configuration the runtime image renders (it builds that image once and removes it afterwards).
  compose: docker-compose.yml parses with and without the batch profiles.
  e2e:     system tests, not run by default (a few minutes): starts the app with scripts/app.sh up and an empty
           review log, runs the API's system tests (containers/api/tests/system) and the Playwright tests
           (containers/frontend/e2e) against it, then stops the app.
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

# System tests: the real app (scripts/app.sh up: the API and nginx serving the built frontend), first called over HTTP
# by the API's system tests (pytest), then driven by a browser (Playwright).
# The API writes decisions to an empty in-memory folder (containers/frontend/e2e/compose.e2e.yml): an empty review log
# at app start, and data/reviews is untouched. Playwright runs in its own image, the version package.json pins, on the
# app's Compose network. The app is stopped whether or not the tests pass. Reports go to
# containers/api/system-report.xml and containers/frontend/test-results/ (JUnit), and containers/frontend/playwright-report/
# (HTML, with traces on failure).
# Stops an already running `scripts/app.sh up` at the end, since both use the same containers.
check_e2e() {
    local status=0 version user_args=()
    version="$(sed -nE 's/.*"@playwright\/test": "([0-9.]+)".*/\1/p' containers/frontend/package.json)"
    if [ -z "$version" ]; then echo "No pinned @playwright/test version in containers/frontend/package.json" >&2; return 1; fi
    # On Linux, run as you, so the reports belong to you (Docker Desktop on macOS maps ownership itself).
    if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then user_args=(--user "$(id -u):$(id -g)"); fi
    export COMPOSE_FILE="docker-compose.yml:containers/frontend/e2e/compose.e2e.yml"
    scripts/app.sh up >&2 || status=$?
    if [ "$status" -eq 0 ]; then
        local tries=0
        until curl -fsS http://localhost:3000/api/health >/dev/null 2>&1; do
            tries=$((tries + 1))
            if [ "$tries" -ge 60 ]; then echo "The review app did not answer on http://localhost:3000 within 2 minutes" >&2; status=1; break; fi
            sleep 2
        done
    fi
    if [ "$status" -eq 0 ]; then
        # API system tests first (containers/api/tests/system, the course tutorial's pattern): pytest in the API's dev
        # shell calls the running API over HTTP. The shell is on the dev network, so the API joins it for this.
        docker network create trustmerge-dev >/dev/null 2>&1 || true
        if ! docker inspect -f '{{json .NetworkSettings.Networks}}' trustmerge-api | grep -q '"trustmerge-dev"'; then
            docker network connect trustmerge-dev trustmerge-api >&2 || status=$?
        fi
        if [ "$status" -eq 0 ]; then
            containers/api/docker-shell.sh bash -c "TM_SYSTEM_API_URL=http://trustmerge-api:9000 \
                pytest -q tests/system --junitxml=system-report.xml" >&2 || status=$?
        fi
    fi
    if [ "$status" -eq 0 ]; then
        # The tests run from a copy inside the container, so its packages never land in containers/frontend; only
        # the reports are copied back.
        # Single quotes on purpose: the variables expand inside the container.
        # shellcheck disable=SC2016
        docker run --rm "${user_args[@]}" --network trustmerge_default --ipc=host \
            -e CI="${CI:-}" -e HOME=/tmp -e PLAYWRIGHT_BASE_URL=http://frontend \
            -v "$ROOT/containers/frontend":/src "mcr.microsoft.com/playwright:v$version-noble" bash -c '
                set -e
                mkdir /tmp/work && cd /tmp/work
                cp -r /src/package.json /src/package-lock.json /src/playwright.config.ts /src/e2e .
                npm ci --no-audit --no-fund >/dev/null
                rc=0
                npx playwright test || rc=$?
                rm -rf /src/test-results /src/playwright-report
                cp -r test-results playwright-report /src/ 2>/dev/null || true
                exit "$rc"' >&2 || status=$?
    fi
    if [ "$status" -ne 0 ]; then docker compose logs api frontend >&2 || true; fi
    scripts/app.sh down >&2 || true
    unset COMPOSE_FILE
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
                npm run lint && npm test -- --reporter=default --reporter=junit --outputFile.junit=report.xml && npm run build && {
                    generated=$(mktemp)
                    trap "rm -f \"$generated\"" EXIT
                    npm exec --no -- openapi-typescript openapi.json --output "$generated" >/dev/null
                    if ! diff -u src/api/schema.d.ts "$generated"; then
                        echo "API types are stale. Run scripts/openapi.sh and commit openapi.json and src/api/schema.d.ts." >&2
                        exit 1
                    fi
                }'
            check_nginx_config ;;
        e2e)
            check_e2e ;;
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
