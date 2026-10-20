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

# Stop the app
app-down:
    docker compose down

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
    docker compose --profile pipeline run --rm fusion fusion-run {{ args }}

# Install evaluation dependencies with the supported Python version.
eval-install:
    cd containers/evaluation && uv sync --locked --python 3.12

# Run the evaluation tests
eval-test:
    cd containers/evaluation && uv run --locked --python 3.12 pytest -q

# Grade in Docker and write data/eval/<name>_<split>.json, e.g. `just eval-run fusion --run /data/runs/<run_id>`
eval-run +args:
    docker compose --profile pipeline run --rm evaluation tm-eval {{ args }}

# Install the locked development dependencies for all components.
setup: ingestion-install fusion-install eval-install api-install frontend-install

# Run the same checks as CI (run `just setup` first on a fresh clone).
check: ingestion-test fusion-test eval-test api-check frontend-check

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
