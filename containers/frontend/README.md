# TrustMerge frontend

React app for reviewing fused company records. It has three screens:

- **Sources** (`/`): pick a pipeline run, see its loaded sources and benchmark
  accuracy, preview a new CSV against the target schema.
- **Review** (`/runs/:runId/review`): work through the values whose confidence
  is below the auto-accept threshold. Accept a candidate, edit it, or mark it
  unresolved. Every decision is logged by the API.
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

Needs Node 22, npm, [just or `./just`](../../README.md#run-the-application), and the API
running on port 9000 (see the [API README](../api/README.md#run-it)). From the
repository root or this directory (with `../../just` in place of `./just`):

```bash
just frontend-dev      # install dependencies and start Vite at http://localhost:5173
```

The app calls relative `/api/...` URLs. In development Vite forwards them to
`http://localhost:9000`. To use another API instance:

```bash
VITE_API_PROXY=http://localhost:9100 just frontend-dev
```

### Without installing Node

`containers/frontend/docker-shell.sh` opens a shell with Node 22 and the locked dependencies, starting in
`/repo/containers/frontend`. Run the npm commands below there, or start the dev server with
`npm run dev -- --host` (http://localhost:5173). It forwards `/api` to the API dev shell
(`containers/api/docker-shell.sh`, then `uvicorn_server`). See
[Develop inside a container](../../README.md#develop-inside-a-container).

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

## Changes since the MS1 mock-up

The MS1 wireframe is not in this repository. The [project plan](../../docs/plan.md),
written on 2026-10-12 from the MS1 proposal and the Milestone 2 page, records what
was proposed for MS2: three screens (upload and sources with a detected column
mapping, static for MS2; a review queue with candidate values, evidence, and Accept,
Edit, and Unresolved; an export page), a queue of rows where sources disagree, with
the agreement count standing in for confidence, and Streamlit unless the team wanted
React.
[`design/TrustMerge.html`](design/TrustMerge.html) is a later mock-up of the same three
screens. It was added on 2026-10-18 in commit `3a772fd`, which also restyled the app to
match it, and it cites `data/normalized/schema_mapping.csv`. It was built against the P1
sample run, which it fetches from the design tool's host and which is not bundled in the
file. Opened from this repository, its Review and Export boards show "Could not load the
sample run". The three boards are therefore also committed as images, rendered on
2026-10-20 with the API's bundled `p1_sample` run (39 companies, 312 values) served in
place of the design tool's copy: [upload](design/mockup-1-upload.png),
[review](design/mockup-2-review.png), and [export](design/mockup-3-export.png). No reason for the redesign is
recorded. The three screens, their order, and the Accept, Edit, and Unresolved actions
are unchanged.

### Compared with the MS1 plan

| Change | Reason in the repo | Code |
|---|---|---|
| React 18, TypeScript, and Vite instead of Streamlit. | The plan weighed Streamlit (fast, Python only) against React (used by the course reference project, better for the MS4 review UI) and recommended Streamlit until MS3 ([plan](../../docs/plan.md), section 3). The [team guide](../../docs/TrustMerge_Team_Guide.pdf), section 11, lists keeping React as still to confirm. No reason is recorded for choosing React for MS2. | `package.json` |
| Every fused value (one company and one attribute) has a confidence from 0 to 1. An **Auto-accept threshold** slider (0.50 to 0.95; the API default is 0.75) splits values into auto-accepted, needs review, and unresolved. The queue holds the values below the threshold instead of rows where sources disagree. | The project goal is "Values above a threshold are accepted automatically. The rest go to a reviewer" ([README](../../README.md)), and the plan's MS3 roadmap has the three-way decision "accept if conf ≥ t; unresolved if no valid candidate or top probability below a floor; otherwise review" ([plan](../../docs/plan.md), section 7). No reason is recorded for building this queue in MS2 instead of the planned disagreement queue. Confidence is source agreement, smoothed "so that one source cannot look certain". P1's own resolver confidence is not reused because it reports 1.0 for most choices, including a wrong merge ([API README](../api/README.md), "How confidence works in MS2"). | `src/pages/ReviewPage.tsx`, `src/components/TriageBar.tsx` |
| Loaded sources keep a static mapping, labelled **Reference columns**. An uploaded CSV also gets a suggested mapping from the API (`POST /api/sources/preview`). | The static mapping follows the plan, and the page says the reference examples "do not show this run’s rows". No reason is recorded for adding the upload preview. | `src/data/sourceCatalog.ts`, `src/components/SourceUpload.tsx` |

### Compared with the 2026-10-18 design

| Change | Reason in the repo | Code |
|---|---|---|
| Sources: **Review this run** replaces **Run matching and reconciliation**. | The API does not expose launching a pipeline (see the overview at the top of this README). | `src/pages/SourcesPage.tsx` |
| Sources: a **Run** selector, record counts from the selected run, and a collapsed **Run details and benchmark accuracy** section. The design showed one fixed set of sources with counts from the raw files. | The API serves several runs (`GET /api/runs`), including the bundled sample, so the page has to pick one. No reason is recorded for collapsing the run details. | `src/pages/SourcesPage.tsx` |
| Sources: a real upload (button or drag and drop) that the API profiles replaces the design's canned **Try a raw MaDI file** previews. | The design notes that uploading "needs the TrustMerge API, which this mock-up does not call". | `src/components/SourceUpload.tsx` |
| Review and Export: decisions are saved through the API instead of browser storage, and there is no **Clear decisions** button. | MS2 asks for back-end interaction, and the plan has a `POST /decisions` log ([plan](../../docs/plan.md), sections 1 and 3). The API's decision log is append-only and has no delete endpoint ([API README](../api/README.md)). | `src/pages/ReviewPage.tsx` |
| The threshold lives in the URL (`?threshold=`) instead of browser storage. | "So every screen, link and browser refresh agrees on them without a global store." | `src/utils/routes.ts` |
| Review: **Same company** and the disabled **Split record (MS3)** became **Dismiss warning for now**, with a note that dismissing does not confirm or change the matched records. | No reason is recorded; the API has no endpoint that confirms or splits a match ([API README](../api/README.md), "Endpoints"). Commit `aa18eca`, "Address frontend review findings and preserve normalized value provenance", which has no message body, replaced **Same company**; the app never had **Split record (MS3)**. | `src/components/CellReview.tsx` |
| Review: an optional note, record details (sources with a value, matched cluster), keyboard shortcuts, and the raw value under a formatted one. The note, the record details, and a line saying what the confidence is based on sit in a collapsed **Note and record details** section. | The note, record details, shortcuts, and raw value were in the app before the redesign. Commit `3a772fd` moved the note and record details into the collapsed section and added the confidence-basis line. No reason is recorded for either. | `src/components/CellReview.tsx`, `src/pages/ReviewPage.tsx` |
| Export: **Highlight** dims the other statuses and keeps every record, where the design's **Show** filter hid records without a matching value. The company search and 50-row pages were kept from before the redesign. | No reason is recorded. | `src/pages/ExportPage.tsx` |
| Export: the provenance summary has an **Evidence and decision history** section (candidate values, links to source records, earlier decisions and notes), and the download buttons fetch the CSV with provenance and the decision log from the API. | The plan includes an `export.csv` endpoint ([plan](../../docs/plan.md), section 3). No reason is recorded for the expanded provenance. | `src/components/ProvenancePanel.tsx`, `src/pages/ExportPage.tsx` |
