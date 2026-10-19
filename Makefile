# TrustMerge make targets. Run `make help` for the list.
.PHONY: help app app-down app-logs api-test api-shell frontend-dev openapi import-p1 ingestion-test fusion-test fusion-run

MADI_DIR ?= data/raw/madi

help: ## List targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# ---------- App (API + review frontend) ----------

app: ## Build and start the API (:9000) and the review app (:3000)
	docker compose up --build -d api frontend
	@echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs"

app-down: ## Stop the app
	docker compose down

app-logs: ## Follow API and frontend logs
	docker compose logs -f api frontend

api-test: ## Run the API test suite with coverage
	cd containers/api && uv run pytest --cov=trustmerge_api --cov-report=term-missing

api-shell: ## Dev shell in the API container (run `uvicorn_server` inside for hot reload)
	cd containers/api && ./docker-shell.sh

openapi: ## Refresh the frontend's copy of the API contract and its TypeScript types
	cd containers/api && uv run python -c "import json; from trustmerge_api.config import load_settings; \
		from trustmerge_api.main import create_app; \
		print(json.dumps(create_app(load_settings()).openapi(), indent=4))" > ../frontend/openapi.json
	cd containers/frontend && npm run gen:api

frontend-dev: ## Vite dev server on :5173, proxying /api to the API on :9000
	cd containers/frontend && npm install && npm run dev

import-p1: ## Import MaDI-Bench P1 stored output as run data/runs/p1_stored (MADI_DIR=path to MaDI-Bench)
	docker compose run --rm --no-deps -v "$(abspath $(MADI_DIR))":/madi:ro api \
		tm-import-pydi \
		--fused "/madi/use cases/companies/base/output/data_fusion/fused.csv" \
		--debug "/madi/use cases/companies/base/output/data_fusion/debug_fusion.jsonl" \
		--scores "/madi/use cases/companies/base/output/data_fusion/fusion_scores_v2.json" \
		--out /data/runs/p1_stored \
		--method "P1 (MaDI-Bench stored output)" \
		--description "Human-designed PyDI pipeline from the MaDI-Bench paper, Companies base task."

# ---------- Pipeline (owners: add ingest / preprocess / match / fuse / evaluate here) ----------

ingestion-test: ## Run the ingestion normalization tests
	cd containers/ingestion && uv run --locked --python 3.12 pytest -q

FUSION_ARGS ?= --method tuned --split validation --clusters gold

fusion-test: ## Run the fusion tests
	cd containers/fusion && uv run --locked --python 3.12 pytest -q

fusion-run: ## Run fusion in Docker, writing a run to data/runs (change with FUSION_ARGS="...")
	docker compose --profile pipeline run --rm fusion fusion-run $(FUSION_ARGS)
