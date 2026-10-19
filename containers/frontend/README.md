# TrustMerge frontend

React app for reviewing fused company records. It has three screens:

- **Sources** (`/`): pick a pipeline run, see its loaded sources and benchmark
  accuracy, preview a new CSV against the target schema.
- **Review** (`/runs/:runId/review`): work through the values whose confidence
  is below the auto-accept threshold. Accept a candidate, edit it, or mark it
  unresolved. Every decision is logged by the API. For a run from the fusion
  container, the threshold starts at the one the engine chose for its error
  tolerance ("none" when no threshold met it, so every value is reviewed);
  moving the slider tries another, and "Use the fusion engine's threshold" goes back.
- **Export** (`/runs/:runId/export`): the consolidated records with a status per
  value, inline provenance for the selected value, and downloads for the CSV and the
  decision log.

The layout follows `design/TrustMerge.html`: a three-step workflow, source
cards and column mappings, candidate review cards, and a consolidated table.
The Export **Highlight** control emphasizes statuses without hiding records.

Loaded-source column mappings and examples in `src/data/sourceCatalog.ts` are
reference metadata from the bundled MaDI base input files and
`data/normalized/schema_mapping.csv`; record counts come from the selected run.
Uploaded CSV previews use the API's actual response. The primary source-page
action opens the selected run for review; launching a pipeline is not exposed
by the API. Run metadata and benchmark scores remain under **Run details**.

Built with React 18, TypeScript, Vite and react-router. API types are generated
from `openapi.json`; the client is in `src/api/client.ts`.

## Run it locally

Needs Node 22, npm, [just](../../README.md#run-the-application), and the API
running on port 9000 (see the [API README](../api/README.md#run-it)). From the
repository root or this directory:

```bash
just frontend-dev      # install dependencies and start Vite at http://localhost:5173
```

The app calls relative `/api/...` URLs. In development Vite forwards them to
`http://localhost:9000`. To use another API instance:

```bash
VITE_API_PROXY=http://localhost:9100 just frontend-dev
```

## Other scripts

Run these npm commands from `containers/frontend`:

```bash
npm test               # unit tests (vitest)
npm run build          # type check, then production build into dist/
npm run preview        # serve dist/ locally
npm run gen:api        # regenerate src/api/schema.d.ts after openapi.json changes
```

After changing the API contract, run `just openapi` to refresh both the OpenAPI
snapshot and its TypeScript types. This requires uv, Python 3.12, and the
frontend dependencies installed by `just frontend-dev` or `npm install`.
Use `just --list` to see all project recipes.

From the repo root or this directory, `just frontend-install`, `just frontend-test`,
`just frontend-build`, and `just frontend-contract-check` run the shared setup
and check commands used by CI. `just frontend-check` runs tests, the production
build, and the API contract check.
See the [root README](../../README.md#development-and-checks) for setup and optional Git hooks.

## Docker

To run the API and frontend together, follow the [Just setup](../../README.md#run-the-application)
and run these commands from the repository root or this directory:

```bash
just app               # frontend: http://localhost:3000; API: http://localhost:9000
just app-logs          # follow API and frontend logs
just app-down          # stop the application
```

The image builds the app with Node and serves it with nginx on port 80.
nginx forwards `/api/` to `http://api:9000`, so run it on the same Docker
network as an API container named (or aliased) `api`; docker compose does this.
To build and run the frontend image separately, use `containers/frontend` as
the working directory:

```bash
docker build -t trustmerge-frontend .
docker run --rm -p 3000:80 --network <compose-network> trustmerge-frontend
```
