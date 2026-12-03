#!/bin/bash
# Run the project's checks, the same ones CI runs, inside each part's development
# container (containers/<part>/docker-shell.sh). Runs from any folder and needs only Docker.
# Stops at the first failing check.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh check.sh`
set -eo pipefail

ALL_PARTS="ingestion matching fusion evaluation ml-workflow api worker frontend compose"
# Minimum line coverage, in percent, of each Python part's code (Milestone 4 asks for at least 50).
COVERAGE_FLOOR=50

usage() {
    cat >&2 <<EOF
Usage: scripts/check.sh [--suite lint|unit|integration|full] [part ...]
  Put --suite before the part names. Each CI job runs one level. Full runs lint and both test levels.
  --list: print the parts included in the default run.
  With no parts, checks all of them: $ALL_PARTS
  Python parts: uv.lock is current, Ruff lint and format checks, then pytest with coverage
            (full suite fails under ${COVERAGE_FLOOR}%; reports go to containers/<part>/).
  mcp:     runs the Node widget tests. The full suite also runs the fake API stdio flow.
  frontend: ESLint, unit tests (writes containers/frontend/report.xml), type check and build, generated API types match openapi.json, and the rendered nginx configuration passes nginx -t.
  compose: docker-compose.yml parses with and without the batch profiles, and its container names and host ports
           follow COMPOSE_PROJECT_NAME, TM_API_PORT and TM_WEB_PORT.
  worker-image: not run by default (it builds the image with all three stage tools): builds the worker's runtime image,
           runs each stage tool with --help, then tm-worker smoke (ingestion, matching and fusion on the small fixtures
           in containers/worker/tests/fixtures). Keeps the image, which Compose reuses.
           TM_WORKER_IMAGE_NO_BUILD=1: use the trustmerge-worker image that is already built.
  e2e-quick: optional local smoke test. Runs real HTTP checks and the CSV upload, review and export browser test (review and export with jobs off).
  e2e:     system tests, not run by default (a few minutes): starts a copy of the app (Compose project
           ${COMPOSE_PROJECT_NAME:-trustmerge}-e2e, free host ports, its own volumes) with an empty review log,
           runs the API's system tests (containers/api/tests/system) and the Playwright tests (containers/frontend/e2e)
           against it, then removes that project and its volumes. Only one e2e run starts at a time on a machine.
           TM_E2E_EXTRA_COMPOSE: more Compose override files, separated by spaces.
           TM_E2E_ONLY: only the Playwright tests that match these words (file names or --grep options).
           TM_E2E_NO_BUILD=1: start the images that are already built.
           TM_E2E_SYSTEM_ARGS: what pytest runs in the API system tests (default: -m "not jev" tests/system).
           TM_JOBS_ENABLED (default true): the app must report that value; with jobs off, the queue and shared-volume checks
           and the job-flow extras are skipped. The extras, which run after the Playwright tests (not when TM_E2E_SYSTEM_ARGS
           holds -m jev): the 3-chunk job must have left a matching/merge.json, then the restart tests (the app runs two workers).
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# The MS4 MCP server can land separately from the CI changes.
if [ -d containers/mcp ]; then ALL_PARTS="$ALL_PARTS mcp"; fi
if [ "${1:-}" = --list ] && [ "$#" -eq 1 ]; then
    echo "$ALL_PARTS"
    exit 0
fi

# Build the review app's runtime image and run `nginx -t` in it. The image's start-up script renders
# containers/frontend/nginx.conf.template with the environment first, so this catches what the unit tests, which only
# read the template, cannot: a placeholder the script does not fill in, a directive nginx does not know, or a mistake
# introduced by the substitution itself. The values are only stand-ins (nginx -t does not call the API). The image has a
# tag of its own, never the dev shell's, and is removed whether or not the check passes. Needs Docker, as every check here.
check_nginx_config() {
    local image="trustmerge-frontend:nginx-check-$$" status=0
    if [[ ${TM_CI_PREBUILT:-0} == 1 ]]; then
        image=trustmerge-frontend:latest
        docker image inspect "$image" >/dev/null || return 1
    else
        docker build --target runtime -t "$image" containers/frontend >&2 || status=$?
    fi
    if [ "$status" -eq 0 ] && ! docker run --rm -e API_KEY=check -e API_UPSTREAM=https://example.com "$image" nginx -t >&2; then
        echo "nginx rejects the configuration rendered from containers/frontend/nginx.conf.template" >&2
        status=1
    fi
    if [[ ${TM_CI_PREBUILT:-0} != 1 ]]; then docker rmi "$image" >/dev/null 2>&1 || true; fi
    return "$status"
}

# Builds the worker image Compose runs (and keeps it), checks each stage tool starts in it, then runs `tm-worker smoke`.
check_worker_image() {
    local image=trustmerge-worker tool
    if [ "${TM_WORKER_IMAGE_NO_BUILD:-}" != 1 ]; then
        docker build --target runtime -f containers/worker/Dockerfile -t "$image" containers >&2
    fi
    for tool in "/opt/venvs/ingestion/bin/python /opt/ingestion/cli.py" \
        "/opt/venvs/matching/bin/python /opt/matching/cli.py" "/opt/venvs/fusion/bin/fusion-run"; do
        # Word splitting is intended: each tool is a command and its script.
        # shellcheck disable=SC2086
        docker run --rm --entrypoint /bin/bash "$image" /app/docker-entrypoint.sh $tool --help >/dev/null || { echo "$tool does not start in the worker image" >&2; return 1; }
    done
    docker run --rm --entrypoint /bin/bash "$image" /app/docker-entrypoint.sh tm-worker run-cloud --help >/dev/null
    local rc=0
    docker run --rm --entrypoint /bin/bash "$image" /app/docker-entrypoint.sh sh -c 'command -v gh || test -e /devhome' >/dev/null 2>&1 || rc=$?
    if [ "$rc" -eq 0 ]; then echo "the worker image includes the GitHub CLI or /devhome, which belong only to a dev stage" >&2; return 1; fi
    docker run --rm --entrypoint /bin/bash --memory 10g \
        -v "$ROOT/containers/worker/tests/fixtures":/fixtures:ro -v "$ROOT/data/raw":/data/raw:ro \
        "$image" /app/docker-entrypoint.sh tm-worker smoke --fixtures /fixtures >&2
}

# Only a job of several chunks runs matching's merge stage, which writes matching/merge.json; the system tests start
# exactly one such job (450 rows at TM_CHUNK_ROWS=200). The API container shares /e2e with the workers.
check_merge_json() {
    local found
    found="$(docker compose exec -T api sh -c 'for f in /e2e/jobs/*/matching/merge.json; do [ -s "$f" ] || exit 1; echo "$f"; done' | tr -d '\r')" || {
        echo "No non-empty /e2e/jobs/*/matching/merge.json: the 3-chunk job did not run the merge stage" >&2
        return 1
    }
    echo "e2e: merge.json found: $found" >&2
}

# One phase of the restart tests: its own pytest call, so the stack can be restarted between phases (the tests skip
# without TM_RESTART_PHASE). Phase 1 makes a finished job, 2 checks it after Redis restarted and starts a slow job,
# 3 checks that the job lost with the workers is failed as worker_lost and that Retry succeeds. Reports: containers/api/test-results/.
run_restart_phase() {
    local phase="$1" project="$2"
    TM_CI_NETWORK=trustmerge-dev scripts/ci-container.sh api bash -c "TM_SYSTEM_API_URL=http://$project-api:9000 TM_RESTART_PHASE=$phase \
        pytest -q tests/system -k restart_phase$phase --junitxml=test-results/system-restart$phase.xml" >&2
}

check_restarts() {
    local project="$1"
    run_restart_phase 1 "$project" || return 1
    echo "e2e: restarting redis" >&2
    docker compose restart redis >&2 || return 1
    run_restart_phase 2 "$project" || return 1
    echo "e2e: restarting the workers while a slow job runs" >&2
    docker compose restart --timeout 1 worker >&2 || return 1
    run_restart_phase 3 "$project"
}

# System tests on the real app (API, nginx with the built frontend, queue, worker): the API's pytest system tests call
# it over HTTP, then Playwright drives it in a browser. It is a Compose project of its own, <project>-e2e, on free host
# ports, and only one e2e run starts at a time on a machine. The API writes decisions to an empty in-memory folder
# (compose.e2e.yml), so data/reviews is untouched. Reports: containers/api/system-report.xml, containers/frontend/test-results/.
check_e2e() {
    local suite="$1" status=0 version user_args=() project web_port extra
    version="$(sed -nE 's/.*"@playwright\/test": "([0-9.]+)".*/\1/p' containers/frontend/package.json)"
    if [ -z "$version" ]; then echo "No pinned @playwright/test version in containers/frontend/package.json" >&2; return 1; fi
    # On Linux, run as you, so the reports belong to you (Docker Desktop on macOS maps ownership itself).
    if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then user_args=(--user "$(id -u):$(id -g)"); fi

    local lock="${XDG_RUNTIME_DIR:-$HOME}/.trustmerge-e2e.lock"
    if command -v flock >/dev/null 2>&1; then
        exec 9>"$lock"
        if ! flock -n 9; then echo "Another e2e run is in progress on this machine; waiting for it ($lock)" >&2; flock 9; fi
    else
        echo "flock is not installed: not checking for another e2e run on this machine" >&2
    fi

    project="${COMPOSE_PROJECT_NAME:-trustmerge}-e2e"
    export COMPOSE_PROJECT_NAME="$project" TM_API_PORT=0 TM_WEB_PORT=0
    export COMPOSE_FILE="docker-compose.yml:containers/frontend/e2e/compose.e2e.yml"
    local jev_stub=0
    if [ "$suite" = full ] && [ -z "${TM_E2E_EXTRA_COMPOSE:-}" ]; then
        COMPOSE_FILE="$COMPOSE_FILE:containers/frontend/e2e/compose.jev.yml"
        jev_stub=1
    fi
    # Word splitting is intended: TM_E2E_EXTRA_COMPOSE is a list of files.
    # shellcheck disable=SC2086
    for extra in ${TM_E2E_EXTRA_COMPOSE:-}; do COMPOSE_FILE="$COMPOSE_FILE:$extra"; done
    # Any leftover of an earlier run of this project goes first, so it cannot hold a stale volume. The same cleanup runs
    # when this subshell ends, however it ends: only this project's containers, network and volumes, never another copy.
    docker compose --profile pipeline --profile matching down -v >&2 || true
    trap 'docker compose --profile pipeline --profile matching down -v >&2 || true' EXIT

    if [ "${TM_E2E_NO_BUILD:-}" = 1 ]; then scripts/app.sh up --no-build >&2 || status=$?; else scripts/app.sh up >&2 || status=$?; fi
    if [ "$status" -eq 0 ]; then
        web_port="$(docker compose port frontend 80 | sed 's/.*://')"
        local tries=0
        until curl -fsS "http://localhost:$web_port/api/health" >/dev/null 2>&1; do
            tries=$((tries + 1))
            if [ "$tries" -ge 60 ]; then echo "The review app did not answer on http://localhost:$web_port within 2 minutes" >&2; status=1; break; fi
            sleep 2
        done
    fi
    # Jobs are on unless TM_JOBS_ENABLED says otherwise (Compose passes it to the API, which reads it the same way).
    # The API must say the same, so a failed call cannot skip the queue checks.
    local jobs_on=false
    case "$(printf '%s' "${TM_JOBS_ENABLED:-true}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')" in
        1 | true | yes | on) jobs_on=true ;;
    esac
    if [ "$status" -eq 0 ]; then
        echo "e2e: jobs_enabled=$jobs_on" >&2
        if ! curl -fsS "http://localhost:$web_port/api/capabilities" 2>/dev/null | grep -q "\"jobs_enabled\":$jobs_on"; then
            echo "/api/capabilities did not answer with \"jobs_enabled\":$jobs_on (TM_JOBS_ENABLED=${TM_JOBS_ENABLED:-true}; also check .env)" >&2
            status=1
        fi
    fi
    if [ "$status" -eq 0 ] && [ "$jobs_on" = true ]; then
        # The worker registered with the queue, so the API sees jobs as available.
        local tries=0
        until curl -fsS "http://localhost:$web_port/api/capabilities" 2>/dev/null | grep -q '"jobs_available":true'; do
            tries=$((tries + 1))
            if [ "$tries" -ge 30 ]; then echo "/api/capabilities did not report jobs_available within a minute (is the worker running?)" >&2; status=1; break; fi
            sleep 2
        done
    fi
    if [ "$status" -eq 0 ] && [ "$jobs_on" = true ]; then
        # Two workers, so two jobs run at once. Each registers with the queue, which /api/capabilities counts.
        scripts/app.sh workers 2 >&2 || status=$?
        local tries=0
        while [ "$status" -eq 0 ] && ! curl -fsS "http://localhost:$web_port/api/capabilities" 2>/dev/null | grep -q '"workers":2'; do
            tries=$((tries + 1))
            if [ "$tries" -ge 30 ]; then echo "/api/capabilities did not report 2 workers within a minute" >&2; status=1; break; fi
            sleep 2
        done
    fi
    if [ "$status" -eq 0 ] && [ "$jobs_on" = true ]; then
        # The API and the worker share /e2e (both run as the same user): each writes a file the other reads.
        if ! { docker compose exec -T api sh -c 'echo from-api > /e2e/probe-api' &&
            docker compose exec -T worker sh -c 'echo from-worker > /e2e/probe-worker' &&
            [ "$(docker compose exec -T worker cat /e2e/probe-api | tr -d '\r')" = from-api ] &&
            [ "$(docker compose exec -T api cat /e2e/probe-worker | tr -d '\r')" = from-worker ]; }; then
            echo "The API and the worker do not share a writable /e2e volume" >&2
            status=1
        fi
    fi
    # TM_E2E_SYSTEM_ARGS is split into words on purpose (test paths or pytest options, and quotes in it are kept).
    local system_args="${TM_E2E_SYSTEM_ARGS:-}" normalized_args
    if [ "$suite" = quick ]; then
        system_args='tests/system/test_system_api.py'
        if [ "$jobs_on" = true ]; then export TM_E2E_ONLY="--grep @quick"; else export TM_E2E_ONLY=review.spec.ts; fi
    fi
    if [ -z "$system_args" ]; then system_args='-m "not jev" tests/system'; fi
    # The merge.json check and the restart tests belong to the baseline pass, not to a pass that selects only Jev tests.
    local job_extras=false
    if [ "$jobs_on" = true ] && [ "$suite" = full ]; then
        normalized_args="$(printf '%s' "$system_args" | tr -d "\"'")"
        case " $normalized_args " in *" -m jev "* | *" -m=jev "*) ;; *) job_extras=true ;; esac
    fi
    if [[ $status == 0 && ${TM_CI_PREBUILT:-0} == 1 ]]; then
        local service expected ids container
        for service in api frontend worker; do
            expected=$(docker image inspect "trustmerge-$service:latest" --format '{{.Id}}')
            if ! ids=$(docker compose ps --status running -q "$service"); then
                status=1
                break
            fi
            if [[ -z $ids && ( $service != worker || $jobs_on == true ) ]]; then
                echo "Compose has no running container for $service." >&2
                status=1
                break
            fi
            for container in $ids; do
                if [[ $(docker inspect "$container" --format '{{.Image}}') != "$expected" ]]; then
                    echo "Compose started a different image for $service." >&2
                    status=1
                fi
            done
        done
    fi
    if [ "$status" -eq 0 ]; then
        # API system tests first (containers/api/tests/system, the course tutorial's pattern): pytest in the API's dev
        # shell calls the running API over HTTP. The shell is on the dev network, so the API joins it for this.
        docker network create trustmerge-dev >/dev/null 2>&1 || true
        if ! docker inspect -f '{{json .NetworkSettings.Networks}}' "$project-api" | grep -q '"trustmerge-dev"'; then
            docker network connect trustmerge-dev "$project-api" >&2 || status=$?
        fi
        if [ "$status" -eq 0 ]; then
            TM_CI_NETWORK=trustmerge-dev scripts/ci-container.sh api bash -c "TM_SYSTEM_API_URL=http://$project-api:9000 \
                pytest -q $system_args --junitxml=system-report.xml" >&2 || status=$?
        fi
    fi
    if [ "$status" -eq 0 ]; then
        # The tests run from a copy inside the container, so its packages never land in containers/frontend; only
        # the reports are copied back. TM_E2E_ONLY is split into words on purpose: file names or --grep options.
        # Single quotes on purpose: the variables expand inside the container.
        # shellcheck disable=SC2016
        docker run --rm "${user_args[@]}" --network "${project}_default" --ipc=host \
            -e CI="${CI:-}" -e HOME=/tmp -e TM_E2E_JEV_STUB="$jev_stub" -e PLAYWRIGHT_BASE_URL=http://frontend -e TM_E2E_ONLY="${TM_E2E_ONLY:-}" \
            -v "$ROOT/containers/frontend":/src "mcr.microsoft.com/playwright:v$version-noble" bash -c '
                set -e
                mkdir /tmp/work && cd /tmp/work
                cp -r /src/package.json /src/package-lock.json /src/playwright.config.ts /src/e2e .
                npm ci --no-audit --no-fund >/dev/null
                rc=0
                # shellcheck disable=SC2086
                npx playwright test $TM_E2E_ONLY || rc=$?
                rm -rf /src/test-results /src/playwright-report
                cp -r test-results playwright-report /src/ 2>/dev/null || true
                exit "$rc"' >&2 || status=$?
    fi
    if [ "$status" -eq 0 ] && [ "$job_extras" = true ]; then check_merge_json || status=$?; fi
    if [ "$status" -eq 0 ] && [ "$job_extras" = true ]; then check_restarts "$project" || status=$?; fi
    if [ "$status" -ne 0 ]; then docker compose logs api frontend worker redis >&2 || true; fi
    return "$status"
}

check() {
    echo "== $1" >&2
    case "$1" in
        ingestion | matching | fusion | evaluation | ml-workflow | api | worker | mcp)
            local cov=. tests="tests/$component_suite" full_coverage= after_pytest=
            case "$1" in
                api) cov=trustmerge_api ;;
                worker) cov=tm_worker ;;
                mcp) cov=trustmerge_mcp ;;
                fusion) cov=fusion_engine ;;
                evaluation) cov=trustmerge_eval ;;
            esac
            local lint="uv lock --check && ruff check . && ruff format --check ."
            if [[ $component_suite == lint ]]; then
                scripts/ci-container.sh "$1" bash -ec "$lint"
                return
            fi
            if [[ $component_suite == full ]]; then
                tests="tests/unit tests/integration"
                full_coverage="--cov-report=html --cov-fail-under=$COVERAGE_FLOOR"
                lint+=" && "
            else
                lint=""
            fi
            if [[ $1 == mcp && $component_suite != unit ]]; then after_pytest=" && python e2e_check.py"; fi
            if [[ $1 == mcp && $component_suite == unit && ${TM_CI_PREBUILT:-0} == 1 ]]; then
                after_pytest=" && node --test tests/unit/widget_harness.test.mjs"
            fi
            TM_CI_SUITE="$component_suite" scripts/ci-container.sh "$1" bash -ec "${lint}pytest -q $tests --cov=$cov --cov-report=term-missing \
                --cov-report=xml --junitxml=report.xml $full_coverage$after_pytest"
            if [[ $1 == mcp && $component_suite != integration && ${TM_CI_PREBUILT:-0} != 1 ]]; then
                docker run --rm --network none -v "$ROOT/containers/mcp:/app:ro" -w /app \
                    node:22-bookworm-slim node --test tests/unit/widget_harness.test.mjs
            fi ;;
        frontend)
            if [[ $component_suite == integration ]]; then
                echo "The frontend's browser tests run with scripts/check.sh e2e." >&2
                return 2
            fi
            scripts/ci-container.sh frontend bash -ec '
                if [[ $1 != unit ]]; then
                    npm run lint
                    npm run build
                    generated=$(mktemp)
                    trap "rm -f \"$generated\"" EXIT
                    npm exec --no -- openapi-typescript openapi.json --output "$generated" >/dev/null
                    if ! diff -u src/api/schema.d.ts "$generated"; then
                        echo "API types are stale. Run scripts/openapi.sh and commit openapi.json and src/api/schema.d.ts." >&2
                        exit 1
                    fi
                fi
                if [[ $1 != lint ]]; then
                    npm test -- --reporter=default --reporter=junit --outputFile.junit=report.xml
                fi' bash "$component_suite"
            if [[ $component_suite != unit ]]; then check_nginx_config; fi ;;
        worker-image)
            check_worker_image ;;
        e2e-quick)
            ( check_e2e quick ) ;;
        e2e)
            # A subshell, so the project name and ports it exports stay out of any check that runs after it.
            ( check_e2e full ) ;;
        compose)
            docker compose config -q
            docker compose --profile pipeline config -q
            docker compose --profile pipeline --profile matching --profile eval config -q
            # Side by side: the container names and the host ports follow the environment.
            rendered="$(COMPOSE_PROJECT_NAME=x TM_API_PORT=9101 TM_WEB_PORT=3101 docker compose config)"
            for expected in "^name: x$" "container_name: x-api" "container_name: x-frontend" 'published: "9101"' 'published: "3101"'; do
                if ! grep -q -- "$expected" <<<"$rendered"; then
                    echo "docker-compose.yml does not follow COMPOSE_PROJECT_NAME, TM_API_PORT and TM_WEB_PORT: no match for $expected" >&2
                    exit 1
                fi
            done ;;
        *)
            echo "Unknown part: $1" >&2
            usage
            exit 2 ;;
    esac
}

component_suite=full
if [ "${1:-}" = --suite ]; then
    case "${2:-}" in
        lint | unit | integration | full) component_suite="$2"; shift 2 ;;
        *) echo "--suite needs lint, unit, integration or full" >&2; exit 2 ;;
    esac
fi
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
