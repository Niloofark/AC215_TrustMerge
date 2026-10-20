# Shared commands for local development, Git hooks, and GitHub Actions.
set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

MADI_DIR := env("MADI_DIR", "data/raw/madi")

# Clusters fusion reads: `gold` (benchmark gold clusters, an oracle that measures fusion alone) or
# `pipeline` (matching's clusters; `just run pipeline` runs matching first)
CLUSTERS := env("CLUSTERS", "gold")

# List available recipes (the default command)
help:
    @{{ quote(just_executable()) }} --list

# Build and start the API (:9000) and the review app (:3000)
app:
    docker compose up --build -d api frontend
    @echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs"

# Stop the app, and remove the exited pipeline containers that `just run` leaves
app-down:
    docker compose --profile pipeline --profile matching down

# Follow API and frontend logs
app-logs:
    docker compose logs -f api frontend

# Run the API test suite with coverage
api-test:
    cd containers/api && uv run --locked pytest --cov=trustmerge_api --cov-report=term-missing

# Dev shell in the API container (run `uvicorn_server` inside for hot reload)
api-shell:
    cd containers/api && ./docker-shell.sh

# Refresh the frontend's copy of the API contract and its TypeScript types
openapi:
    cd containers/api && uv run --locked python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > ../frontend/openapi.json
    cd containers/frontend && npm run gen:api

# Vite dev server on :5173, proxying /api to the API on :9000
frontend-dev:
    cd containers/frontend && npm install && npm run dev

# Import stored P1 output into data/runs/p1_stored; optionally pass the MaDI-Bench path
import-p1 madi_dir=MADI_DIR:
    docker compose run --rm --no-deps -v {{ quote(absolute_path(madi_dir) + ":/madi:ro") }} api \
        tm-import-pydi \
        --fused "/madi/use cases/companies/base/output/data_fusion/fused.csv" \
        --debug "/madi/use cases/companies/base/output/data_fusion/debug_fusion.jsonl" \
        --scores "/madi/use cases/companies/base/output/data_fusion/fusion_scores_v2.json" \
        --out /data/runs/p1_stored \
        --method "P1 (MaDI-Bench stored output)" \
        --description "Human-designed PyDI pipeline from the MaDI-Bench paper, Companies base task."

# Install the pinned DVC release with Google Cloud Storage support as a uv tool
dvc-install:
    uv tool install --python 3.12 "dvc[gs]==3.67.1"

# Install DVC, run `dvc init` if needed, and optionally set the default remote URL
dvc-setup remote="": dvc-install
    #!/usr/bin/env sh
    set -eu
    # Call the uv-installed binary so the pinned version runs even if dvc is not on PATH.
    dvc="$(uv tool dir --bin)/dvc"
    if [ -d .dvc ]; then
        echo "DVC is already initialized in this checkout."
    else
        "$dvc" init
    fi
    remote={{ quote(remote) }}
    if [ -n "$remote" ]; then
        "$dvc" remote add --default --force storage "$remote"
    elif [ -z "$("$dvc" remote list)" ]; then
        echo "No DVC remote is configured. Set one with: just dvc-setup gs://<bucket>/<path>"
    fi
    echo "DVC $("$dvc" --version) is set up. Commit any changes to .dvc/ and .dvcignore."

# Upload DVC-tracked data (the data/*.dvc pointers) to the default remote
data-push: (_dvc-remote "push")

# Download DVC-tracked data from the default remote
data-pull: (_dvc-remote "pull")

# Show DVC-tracked data changed locally, then what differs from the default remote
data-status: (_dvc-remote "status") (_dvc-remote "status" "--cloud")

# Run a DVC command that needs the default remote, or explain how to set one
_dvc-remote +args:
    #!/usr/bin/env sh
    set -eu
    dvc="$(uv tool dir --bin)/dvc"
    if [ ! -x "$dvc" ]; then
        echo "DVC is not installed. Run: just dvc-setup" >&2
        exit 1
    fi
    if ! "$dvc" remote default >/dev/null 2>&1; then
        echo "No default DVC remote is configured. Set one with: just dvc-setup gs://<bucket>/<path>" >&2
        exit 1
    fi
    "$dvc" {{ args }}

# Pipeline owners: add ingest / match / fuse / evaluate recipes here.

# Rebuild the ingestion image and rewrite data/normalized from data/raw (no Gemini call)
ingest:
    docker compose run --rm --build -T ingestion

# Rebuild the matching image and rewrite data/matching from the committed data/normalized
match:
    #!/usr/bin/env bash
    set -euo pipefail
    # Same provenance as `just run`: the commit, marked -dirty when the code differs from it.
    GIT_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
    if [ -n "$GIT_SHA" ] && [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc' 2>/dev/null)" ]; then
        GIT_SHA="$GIT_SHA-dirty"
    fi
    export GIT_SHA
    docker compose run --rm --build --no-deps -T matching

# Run the ingestion normalization tests
ingestion-test:
    cd containers/ingestion && uv run --locked --python 3.12 pytest -q

# Install fusion dependencies with the supported Python version.
fusion-install:
    cd containers/fusion && uv sync --locked --python 3.12

# Run the fusion tests (benchmark tests skip without a full MaDI-Bench clone)
fusion-test:
    cd containers/fusion && uv run --locked --python 3.12 pytest -q

# Run fusion in Docker and write a run to data/runs; pass options to change the default
fusion-run *args="--method tuned --split validation --clusters gold":
    docker compose --profile pipeline run --rm --no-deps fusion fusion-run {{ args }}

# Run ingestion, matching (with `pipeline`), and fusion, start the API and app on the new run, then `dvc add data/runs`
run clusters=CLUSTERS:
    #!/usr/bin/env bash
    set -euo pipefail
    # Compose reads these three variables in the fusion service.
    export CLUSTERS={{ quote(clusters) }}
    case "$CLUSTERS" in
        gold | pipeline) ;;
        *) echo "clusters must be gold or pipeline, not '$CLUSTERS'" >&2; exit 1 ;;
    esac
    export RUN_ID="$(date -u +%Y%m%d-%H%M)_tuned_validation_${CLUSTERS}"
    export GIT_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
    # Mark a run whose code differs from the commit: changed or untracked files go into the image
    # builds. data/runs.dvc is left out, because the previous `just run` rewrote it.
    if [ -n "$GIT_SHA" ] && [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc' 2>/dev/null)" ]; then
        GIT_SHA="$GIT_SHA-dirty"
    fi
    if [ -e "data/runs/$RUN_ID" ]; then
        echo "data/runs/$RUN_ID already exists. Run ids have minute resolution; retry in a minute." >&2
        exit 1
    fi
    # `dvc add` records only the runs on this machine. If data/runs does not match the committed
    # pointer before this run (for example, its runs were never pulled), skip it so none are dropped.
    dvc="$(uv tool dir --bin 2>/dev/null || true)/dvc"
    dvc_in_sync=yes
    if [ -x "$dvc" ] && [ -f data/runs.dvc ] && ! "$dvc" status -q data/runs.dvc > /dev/null 2>&1; then
        dvc_in_sync=no
    fi
    logs="data/logs/$RUN_ID"
    mkdir -p "$logs"
    started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    # With matching's clusters, the matching profile runs matching between ingestion and fusion.
    if [ "$CLUSTERS" = pipeline ]; then
        profiles=(--profile pipeline --profile matching)
        batch=(ingestion matching fusion)
    else
        profiles=(--profile pipeline)
        batch=(ingestion fusion)
    fi
    stages=("${batch[@]}" api frontend)

    # Each stage's log, and one line per container with its timing. The one-shot containers are
    # new for every run; the API and web server may be reused, so their logs start at this run.
    save_logs() {
        for stage in "${stages[@]}"; do
            if [ "$stage" = api ] || [ "$stage" = frontend ]; then
                docker compose logs --no-color --since "$started" "$stage" > "$logs/$stage.log" 2>&1 || true
            else
                docker compose "${profiles[@]}" logs --no-color "$stage" > "$logs/$stage.log" 2>&1 || true
            fi
        done
        docker compose "${profiles[@]}" ps -a > "$logs/compose-ps.txt" 2>&1 || true
        {
            echo "run_id $RUN_ID | clusters $CLUSTERS | git ${GIT_SHA:-unknown} | started $started"
            echo "build ${build_seconds:--} s | pipeline and app start ${up_seconds:--} s"
            printf '%-10s %-8s %-4s %-31s %-31s %s\n' stage state exit started_utc finished_utc seconds
            for stage in "${stages[@]}"; do
                docker inspect -f '{{{{.State.Status}} {{{{.State.ExitCode}} {{{{.State.StartedAt}} {{{{.State.FinishedAt}}' \
                    "trustmerge-$stage" 2>/dev/null | awk -v stage="$stage" '
                    # Seconds since midnight of a Docker UTC timestamp (2026-10-18T20:10:01.123456789Z).
                    function sod(t, p) { split(t, p, /[T:Z]/); return p[2] * 3600 + p[3] * 60 + p[4] }
                    NF < 4 { printf "%-10s absent\n", stage; next }
                    {
                        finished = "-"; seconds = "-"
                        if ($1 == "exited") {
                            finished = $4; seconds = sod($4) - sod($3)
                            if (seconds < 0) seconds += 86400
                            seconds = sprintf("%.1f", seconds)
                        }
                        printf "%-10s %-8s %-4s %-31s %-31s %s\n", stage, $1, $2, $3, finished, seconds
                    }' || true
            done
        } > "$logs/stages.txt"
    }
    on_exit() {
        status=$?
        if [ "$status" -eq 0 ]; then
            return
        fi
        # The pipeline and the app are already up; only recording the data version failed.
        if [ "${pipeline_ok:-no}" = yes ]; then
            echo "The run succeeded and the app is up, but dvc add data/runs failed (exit $status)." >&2
            echo "Fix the DVC error, then run dvc add data/runs by hand." >&2
            return
        fi
        save_logs
        # Fusion creates its run folder before it reads any input and writes manifest.json last.
        # Remove a run it did not finish, so the next `dvc add` does not record it; its log is in $logs.
        if [ -d "data/runs/$RUN_ID" ] && [ ! -f "data/runs/$RUN_ID/manifest.json" ]; then
            rm -rf "data/runs/$RUN_ID"
            echo "Removed the unfinished run folder data/runs/$RUN_ID." >&2
        # Compose still starts fusion when matching, an optional dependency, fails, so fusion can
        # finish on an earlier run's data/matching. Remove that run too.
        elif [ -d "data/runs/$RUN_ID" ] && [ -n "${upstream_failed:-}" ]; then
            rm -rf "data/runs/$RUN_ID"
            echo "Removed data/runs/$RUN_ID: $upstream_failed failed, so fusion read stale input." >&2
        fi
        # `up` recreates the API and the web server before the pipeline runs, and leaves them stopped
        # when ingestion fails. Start them again on the runs that already exist.
        echo "Starting the API and the web server on the existing runs." >&2
        docker compose up -d api frontend >&2 || true
        echo "just run failed (exit $status). Stage logs: $logs/" >&2
    }
    trap on_exit EXIT

    # Remove the previous one-shot containers, so their logs hold this run only.
    docker compose --profile pipeline --profile matching rm -fs ingestion matching fusion
    SECONDS=0
    docker compose "${profiles[@]}" build
    build_seconds=$SECONDS
    SECONDS=0
    # Starts ingestion, then matching (with its profile) and fusion once the stage before exits 0,
    # then the API after fusion, then the frontend once the API is healthy, so the API is healthy
    # when this returns.
    docker compose "${profiles[@]}" up -d
    up_seconds=$SECONDS
    # Compose only warns when fusion, an optional dependency of the API, fails, and starts the
    # API anyway, so check that every one-shot stage ran and exited 0.
    for stage in "${batch[@]}"; do
        state="$(docker inspect -f '{{{{.State.Status}} {{{{.State.ExitCode}}' "trustmerge-$stage")"
        if [ "$state" != "exited 0" ]; then
            if [ "$stage" != fusion ]; then
                upstream_failed="$stage"
            fi
            echo "$stage did not exit 0 (state: $state); see $logs/$stage.log" >&2
            exit 1
        fi
    done
    if ! docker compose exec -T api curl -fsS "http://localhost:9000/api/runs/$RUN_ID" > /dev/null; then
        echo "The API does not serve run $RUN_ID; see $logs/api.log" >&2
        exit 1
    fi
    save_logs
    cat "$logs/stages.txt"
    echo
    echo "Run id: $RUN_ID"
    if [ "$CLUSTERS" = gold ]; then
        echo "Clusters: benchmark gold clusters (an oracle; just run pipeline uses matching's clusters)"
    else
        echo "Clusters: matching's data/matching/membership.csv (not versioned with DVC yet)"
    fi
    echo "Review app: http://localhost:3000/?run=$RUN_ID   API docs: http://localhost:9000/docs"
    echo "Run folder: data/runs/$RUN_ID/   Stage logs: $logs/"

    pipeline_ok=yes

    # Record the new data version. Pushing needs the team key, so it stays a separate step.
    # A fusion run folder starts with run.log and ends with manifest.json; imported runs have neither.
    incomplete=""
    for dir in data/runs/*/; do
        if [ -f "$dir/run.log" ] && [ ! -f "$dir/manifest.json" ]; then
            incomplete="$incomplete ${dir%/}"
        fi
    done
    if [ ! -x "$dvc" ]; then
        echo "DVC is not installed, so data/runs was not recorded. Run: just dvc-setup" >&2
        echo "Then: dvc add data/runs, commit data/runs.dvc, and just data-push" >&2
    elif [ "$dvc_in_sync" = no ]; then
        echo "data/runs did not match data/runs.dvc before this run, so dvc add was skipped: runs in the" >&2
        echo "pointer may be missing here (never pulled), or runs here may not be recorded yet (for example" >&2
        echo "from just fusion-run). Check with dvc status data/runs.dvc, run just data-pull if runs are" >&2
        echo "missing, then dvc add data/runs." >&2
    elif [ -n "$incomplete" ]; then
        echo "dvc add was skipped: these fusion run folders have no manifest.json:$incomplete" >&2
        echo "Delete the unfinished ones, then run dvc add data/runs." >&2
    else
        "$dvc" add data/runs
        echo "Next: commit data/runs.dvc, then upload the data with just data-push (needs the team key)"
    fi

# Install matching dependencies with the supported Python version.
matching-install:
    cd containers/matching && uv sync --locked --python 3.12

# Run the matching tests
matching-test:
    cd containers/matching && uv run --locked --python 3.12 pytest -q

# Install evaluation dependencies with the supported Python version.
eval-install:
    cd containers/evaluation && uv sync --locked --python 3.12

# Run the evaluation tests
eval-test:
    cd containers/evaluation && uv run --locked --python 3.12 pytest -q

# Grade in Docker and write data/eval/<name>_<split>.json, e.g. `just eval-run fusion --run /data/runs/<run_id>`
[positional-arguments]
eval-run +args:
    #!/usr/bin/env bash
    set -euo pipefail
    # Same provenance as `just run`: the commit, marked -dirty when the code differs from it.
    GIT_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
    if [ -n "$GIT_SHA" ] && [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc' 2>/dev/null)" ]; then
        GIT_SHA="$GIT_SHA-dirty"
    fi
    export GIT_SHA
    # --build: the code is baked into the image, so rebuild it (cached layers make this quick) to grade with this code.
    docker compose --profile eval run --rm --build --no-deps evaluation tm-eval "$@"

# Install the locked development dependencies for all components.
setup: ingestion-install matching-install fusion-install eval-install api-install frontend-install

# Run the same checks as CI (run `just setup` first on a fresh clone).
check: ingestion-test matching-test fusion-test eval-test api-check frontend-check compose-check

# Check that docker-compose.yml parses with and without the batch profiles (no daemon needed)
compose-check:
    docker compose config -q
    docker compose --profile pipeline config -q
    docker compose --profile pipeline --profile matching --profile eval config -q

# Install ingestion dependencies with the supported Python version.
ingestion-install:
    cd containers/ingestion && uv sync --locked --python 3.12

# Install API dependencies; Python comes from containers/api/.python-version.
api-install:
    cd containers/api && uv sync --locked

# Check API lint rules.
api-lint:
    cd containers/api && uv run --locked ruff check .

# Check API formatting without changing files.
api-format-check:
    cd containers/api && uv run --locked ruff format --check .

# Run all API checks.
api-check: api-lint api-format-check api-test

# Install frontend dependencies from package-lock.json.
frontend-install:
    cd containers/frontend && npm ci

# Run frontend unit tests.
frontend-test:
    cd containers/frontend && npm test

# Type-check the frontend and build the production bundle.
frontend-build:
    cd containers/frontend && npm run build

# Verify generated API types without overwriting the working copy.
frontend-contract-check:
    #!/usr/bin/env sh
    set -eu
    cd containers/frontend
    generated=$(mktemp)
    trap 'rm -f "$generated"' EXIT HUP INT TERM
    npm exec --no -- openapi-typescript openapi.json --output "$generated"
    if ! diff -u src/api/schema.d.ts "$generated"; then
        echo "API types are stale. Run 'just openapi' and commit openapi.json and src/api/schema.d.ts." >&2
        exit 1
    fi

# Run all frontend checks, including API type consistency.
frontend-check: frontend-test frontend-build frontend-contract-check

# Check staged whitespace/conflict markers and API working-tree style when relevant.
pre-commit:
    #!/usr/bin/env sh
    set -eu
    git diff --cached --check
    if git diff --cached --quiet -- containers/api; then
        exit 0
    else
        status=$?
        if [ "$status" -ne 1 ]; then
            exit "$status"
        fi
    fi
    {{ quote(just_executable()) }} api-lint api-format-check

# Check the current working tree before pushing; dependencies must be installed.
pre-push: check

# Enable the tracked Git hooks in this clone without replacing existing hooks.
hooks-install:
    #!/usr/bin/env sh
    set -eu
    configured=$(git config --get core.hooksPath || true)
    case "$configured" in
        .githooks) ;;
        "")
            for hook in "$(git rev-parse --git-path hooks)"/*; do
                case "$hook" in *.sample) continue ;; esac
                if [ -f "$hook" ] && [ -x "$hook" ]; then
                    echo "Existing Git hook found: $hook. Integrate it before enabling .githooks." >&2
                    exit 1
                fi
            done
            ;;
        *)
            echo "core.hooksPath is already set to '$configured'. Integrate those hooks before enabling .githooks." >&2
            exit 1
            ;;
    esac
    git config --local core.hooksPath .githooks
    echo "Enabled pre-commit and pre-push hooks for this clone."
