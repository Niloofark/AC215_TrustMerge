# Shared commands for local development, Git hooks, and GitHub Actions.
set shell := ["sh", "-eu", "-c"]

# List available recipes.
default:
    @just --list

# Build and start the API (:9000) and review app (:3000).
app:
    docker compose up --build -d api frontend
    @echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs"

# Stop the application containers.
app-down:
    docker compose down

# Follow application logs.
app-logs:
    docker compose logs -f api frontend

# Open the API development container (run `uvicorn_server` inside).
api-shell:
    cd containers/api && ./docker-shell.sh

# Install frontend dependencies and start Vite on :5173; requires the API on :9000.
frontend-dev: frontend-install
    cd containers/frontend && npm run dev

# Import stored P1 output: `just import-p1 data/upstream/madi`.
[positional-arguments]
import-p1 madi_dir="data/raw/madi":
    #!/usr/bin/env sh
    set -eu
    madi_path=$(CDPATH= cd -- "$1" && pwd)
    docker compose run --rm --no-deps -v "$madi_path:/madi:ro" api \
        tm-import-pydi \
        --fused "/madi/use cases/companies/base/output/data_fusion/fused.csv" \
        --debug "/madi/use cases/companies/base/output/data_fusion/debug_fusion.jsonl" \
        --scores "/madi/use cases/companies/base/output/data_fusion/fusion_scores_v2.json" \
        --out /data/runs/p1_stored \
        --method "P1 (MaDI-Bench stored output)" \
        --description "Human-designed PyDI pipeline from the MaDI-Bench paper, Companies base task."

# Install the locked development dependencies for all three components.
setup: ingestion-install api-install frontend-install

# Run the same checks as CI (run `just setup` first on a fresh clone).
check: ingestion-test api-check frontend-check

# Install ingestion dependencies with the supported Python version.
ingestion-install:
    cd containers/ingestion && uv sync --locked --python 3.12

# Run the offline ingestion tests.
ingestion-test:
    cd containers/ingestion && uv run --locked --python 3.12 pytest -q

# Install API dependencies; Python comes from containers/api/.python-version.
api-install:
    cd containers/api && uv sync --locked

# Check API lint rules.
api-lint:
    cd containers/api && uv run --locked ruff check .

# Check API formatting without changing files.
api-format-check:
    cd containers/api && uv run --locked ruff format --check .

# Run API tests with coverage, including the OpenAPI snapshot check.
api-test:
    cd containers/api && uv run --locked pytest --cov=trustmerge_api --cov-report=term-missing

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

# Refresh the OpenAPI snapshot and frontend types after an API contract change.
openapi:
    cd containers/api && uv run --locked python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > ../frontend/openapi.json
    cd containers/frontend && npm run gen:api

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
    just api-lint api-format-check

# Run the full check suite before pushing; dependencies must be installed.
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
