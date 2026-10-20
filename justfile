# Shared commands for local development, Git hooks, and GitHub Actions.
set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

MADI_DIR := env("MADI_DIR", "data/raw/madi")

# List available recipes (the default command)
help:
    @{{ quote(just_executable()) }} --list

# Build and start the API (:9000) and the review app (:3000)
app:
    docker compose up --build -d api frontend
    @echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs"

# Stop the app and remove any exited batch containers.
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

# Record completed fusion and imported runs in DVC.
data-record:
    #!/usr/bin/env bash
    set -euo pipefail
    dvc="$(uv tool dir --bin)/dvc"
    if [ ! -x "$dvc" ]; then
        echo "DVC is not installed. Run: just dvc-setup" >&2
        exit 1
    fi
    for run in data/runs/*/; do
        if [ -f "${run}run.log" ] && [ ! -f "${run}manifest.json" ]; then
            echo "Incomplete fusion run: $run. Inspect and remove it before recording data/runs." >&2
            exit 1
        fi
    done
    "$dvc" data status --granular --json data/runs | uv run --quiet --python 3.12 python -c '
    import json, sys
    status = json.load(sys.stdin)
    unsafe = status.get("not_in_cache") or any(
        status.get(part, {}).get(kind)
        for part in ("committed", "uncommitted")
        for kind in ("deleted", "unknown", "renamed")
    )
    if unsafe:
        sys.exit(
            "Cannot record missing or unverifiable shared runs. Back up new local runs. "
            "If data/runs.dvc was rewritten, restore it from a trusted Git commit before "
            "using just data-pull. Restore your complete new run folders, then retry."
        )
    '
    "$dvc" add data/runs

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
    # Suppress gRPC transport info logs while retaining errors and caller overrides.
    export GRPC_VERBOSITY="${GRPC_VERBOSITY:-ERROR}"
    if ! "$dvc" remote default >/dev/null 2>&1; then
        echo "No default DVC remote is configured. Set one with: just dvc-setup gs://<bucket>/<path>" >&2
        exit 1
    fi
    "$dvc" {{ args }}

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
    docker compose --profile pipeline run --rm --build --no-deps -T matching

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

# Run ingestion, matching, and fusion in order, then start the API and app.
run:
    #!/usr/bin/env bash
    set -euo pipefail
    export COMPOSE_PROFILES=pipeline,matching
    GIT_SHA="$(git rev-parse HEAD)"
    # Re-recording the run pointer does not change the code in the images.
    if [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc')" ]; then
        GIT_SHA="$GIT_SHA-dirty"
    fi
    export GIT_SHA
    docker compose run --rm --build --no-deps -T ingestion
    docker compose run --rm --build --no-deps -T matching
    docker compose run --rm --build --no-deps -T fusion fusion-run --method tuned --split validation --clusters pipeline
    docker compose up --build -d --no-deps --wait api frontend
    echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs"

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
