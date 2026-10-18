# TrustMerge frontend

React app for reviewing fused company records. It has three screens:

- **Sources** (`/`): pick a pipeline run, see its loaded sources and benchmark
  accuracy, preview a new CSV against the target schema.
- **Review** (`/runs/:runId/review`): work through the values whose confidence
  is below the auto-accept threshold. Accept a candidate, edit it, or mark it
  unresolved. Every decision is logged by the API.
- **Export** (`/runs/:runId/export`): the consolidated records with a status per
  value, a provenance panel per value, and downloads for the CSV and the
  decision log.

Built with React 18, TypeScript, Vite and react-router. API types are generated
from `openapi.json`; the client is in `src/api/client.ts`.

## Run it locally

Needs Node 22 and the API running (see `containers/api`).

```bash
npm install
npm run dev            # http://localhost:5173
```

The app calls relative `/api/...` URLs. In development Vite forwards them to
`http://localhost:9000`. To use another API instance:

```bash
VITE_API_PROXY=http://localhost:9100 npm run dev
```

## Other scripts

```bash
npm test               # unit tests (vitest)
npm run build          # type check, then production build into dist/
npm run preview        # serve dist/ locally
npm run gen:api        # regenerate src/api/schema.d.ts after openapi.json changes
                       # (from the repo root, `just openapi` refreshes openapi.json from the API and runs this)
```

From the repo root, `just frontend-install`, `just frontend-test`,
`just frontend-build`, and `just frontend-contract-check` run the shared setup
and check commands used by CI. See the [root README](../../README.md#development-and-checks)
for `just` setup and the optional Git hooks.

## Docker

The image builds the app with Node and serves it with nginx on port 80.
nginx forwards `/api/` to `http://api:9000`, so run it on the same Docker
network as an API container named (or aliased) `api`; docker compose does this.

```bash
docker build -t trustmerge-frontend .
docker run --rm -p 3000:80 --network <compose-network> trustmerge-frontend
```
