# TrustMerge recipes. Run `just` or `just --list` for the list.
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
    cd containers/api && uv run pytest --cov=trustmerge_api --cov-report=term-missing

# Dev shell in the API container (run `uvicorn_server` inside for hot reload)
api-shell:
    cd containers/api && ./docker-shell.sh

# Refresh the frontend's copy of the API contract and its TypeScript types
openapi:
    cd containers/api && uv run python -c "import json; from trustmerge_api.config import load_settings; from trustmerge_api.main import create_app; print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > ../frontend/openapi.json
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

# Pipeline owners: add ingest / preprocess / match / fuse / evaluate recipes here.

# Run the ingestion normalization tests
ingestion-test:
    cd containers/ingestion && uv run --locked --python 3.12 pytest -q
