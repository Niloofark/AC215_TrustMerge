# TrustMerge frontend

React app for reviewing fused company records. It has three screens:

- **Sources** (`/`, step "1. Sources"): pick a pipeline run, see its loaded sources and benchmark
  accuracy, preview another CSV, start a job, and follow recent jobs.
- **New job** (`/jobs/new`): map a CSV, type one company, or paste public text about one company, then choose the matching and fusion methods. Paste text appears only when jobs and text reading are available. It sends the text to Google's Gemini model on Vertex AI, shows each supported value with its source quote, and never starts a job until **Start the job** is clicked.
- **Job** (`/jobs/:jobId`): follow each pipeline stage, open a finished run, or retry a failed job.
- **Review** (`/runs/:runId/review`): work through the values whose confidence
  is below the auto-accept threshold. Accept a candidate, edit it, or mark it
  unresolved. Every decision is logged by the API. Single-key shortcuts are off
  until the reviewer ticks **Use keyboard shortcuts** under the page's **Keyboard
  shortcuts** (remembered in the browser's local storage).
- **Export** (`/runs/:runId/export`): the consolidated records with a status per
  value, inline provenance for the selected value, and downloads for the CSV and the
  decision log.

The layout follows `design/TrustMerge.html`: a three-step workflow, source
cards and column mappings, candidate review cards, and a consolidated table.
The Export **Highlight** control emphasizes statuses without hiding records.

Loaded-source column mappings and examples in `src/data/sourceCatalog.ts` are
reference metadata from the bundled MaDI base input files and
`data/normalized/schema_mapping.csv`; record counts come from the selected run.
A source that a run added through the upload pipeline shows its own columns and
the mapping it ran with, from the run summary. Uploaded CSV previews use the
API's actual response. A preview is not stored and does not add a source by itself;
**Run the pipeline with this file** opens the confirmed mapping before it queues the job.
The file stays in browser memory during that navigation and must be picked again after a refresh.
The run picker labels a run that
added a source (`… · adds <source>`, plus "from the app" when it was started
there), and the app never opens such a run by default. Run metadata and
benchmark scores remain under **Run details**.

Built with React 18, TypeScript, Vite and react-router. API types are generated
from `openapi.json`; the client is in `src/api/client.ts`.

## Run it locally

`containers/frontend/docker-shell.sh` opens a shell with Node 22 and the locked dependencies, starting in
`/repo/containers/frontend`, so only Docker is needed. Run the npm commands below there, or start the dev
server with `npm run dev -- --host` (http://localhost:5173). It forwards `/api` to the API dev shell
(`containers/api/docker-shell.sh`, then `uvicorn_server`). See
[Develop inside a container](../../README.md#develop-inside-a-container).

With Node 22 and npm on your computer instead, and the API running on port 9000 (see the
[API README](../api/README.md#run-it)), run from this directory:

```bash
npm install && npm run dev      # start Vite at http://localhost:5173
```

The app calls relative `/api/...` URLs. In development Vite forwards them to
`http://localhost:9000`. To use another API instance:

```bash
VITE_API_PROXY=http://localhost:9100 npm run dev
```

Vite's proxy cannot add the API key (`X-API-Key`), which the deployed API requires, so pointing it at
`https://trustmerge-api-587577989771.us-central1.run.app` gets HTTP 401 for every call but `/api/health`. To
develop against the deployed data, point it at the deployed review app instead: its nginx adds the key, and
you need none (`VITE_API_PROXY=https://trustmerge-app-587577989771.us-central1.run.app npm run dev`).
Decisions you record there are written to the deployed demo.

## Other scripts

Run these npm commands from `containers/frontend`:

```bash
npm run lint           # ESLint (warnings fail it too)
npm test               # unit tests (vitest)
npm run e2e            # Playwright system tests against the app on :3000 (see docs/testing.md)
npm run build          # type check, then production build into dist/
npm run preview        # serve dist/ locally
npm run gen:api        # regenerate src/api/schema.d.ts after openapi.json changes
```

After changing the API contract, run `scripts/openapi.sh` from the repository root to refresh both the
OpenAPI snapshot and its TypeScript types; it uses the development containers, so it needs only Docker.

`scripts/check.sh frontend` runs the same checks as CI in the development container: ESLint, the tests, the
type check and production build, and the check that the generated API types match `openapi.json`.
`scripts/check.sh e2e` starts the app and runs the Playwright tests in `e2e/` against it
([docs/testing.md](../../docs/testing.md#the-system-test)).
See the [root README](../../README.md#development-and-checks) for the other checks.

## Docker

To run the API and frontend together, run these commands from the repository root
([Run the application](../../README.md#run-the-application)):

```bash
scripts/app.sh up      # frontend: http://localhost:3000; API: http://localhost:9000
scripts/app.sh logs    # follow API and frontend logs
scripts/app.sh down    # stop the application
```

The image builds the app with Node and serves it with nginx on port 80.
nginx forwards `/api/` to the address in the environment variable `API_UPSTREAM`,
which is `http://api:9000` unless you set it, so run it on the same Docker
network as an API container named (or aliased) `api`; docker compose does this.
`nginx.conf.template` is rendered when the container starts (the official nginx
image's start-up script substitutes `API_UPSTREAM`, `API_KEY` and the DNS servers from
`/etc/resolv.conf`, and nothing else: the Dockerfile's `NGINX_ENVSUBST_FILTER` lists the three
names), and the API's address is looked up when a request arrives,
so nginx starts even when the API is not up yet. nginx sends the API's own host
name as the `Host` header, which Cloud Run needs. `API_UPSTREAM` must have no path
and no trailing slash (`https://host`, not `https://host/` or `https://host/api`):
with a variable, a `proxy_pass` that has a path replaces every request's path with
it, so every call would go to that one path. Cloud Run's URL, which
`scripts/deploy.sh app` passes, has none. The same image runs on Cloud Run
with `API_UPSTREAM` set to the API's https URL (`scripts/deploy.sh app`; see
[The review app](../../README.md#the-review-app)).
nginx forwards the calls without the caller's credentials: it removes a caller's `Authorization`
and `X-Serverless-Authorization` headers, so the deployed API has to be
public (`scripts/deploy.sh api --public`), and `scripts/deploy.sh app` stops when it is not.

`API_KEY` is the API's key, which nginx adds to every forwarded call as the header `X-API-Key`
(replacing one the caller sent), so the browser never holds it. On Cloud Run it comes from the
Secret Manager secret `trustmerge-api-key` (`scripts/deploy.sh app`); the image sets it to empty,
and an empty `API_KEY` sends no header, which is right for Docker Compose, where the API has no
key. The image must set it, even empty: the start-up script leaves the placeholder of an unset
variable as it is, and nginx refuses to start. Use a key of letters and digits: nginx would read a
dollar sign in it as a variable. A deployed API refuses calls without the right key with HTTP 401,
so with a wrong or missing `API_KEY` every `/api/` call through the app answers 401. Callers who do not
have the key (the graders, or you) use the deployed app's `/api/` path, where its nginx adds it:
`curl https://trustmerge-app-587577989771.us-central1.run.app/api/runs`.

nginx also limits the calls it forwards, per app instance, not per visitor: behind Cloud Run every
request seems to come from Google's front end, so a per-visitor key would not work. `/api/` allows
30 requests a second with a burst of 300, and POST, PUT, PATCH and DELETE 2 a second with a burst of
20 (a separate zone, keyed on a `map` that is empty for other methods, which nginx does not count);
over the limit nginx answers 429 itself, with the JSON body `{"detail": "Too many requests; try again in a
moment."}` that the app's error message shows. Each step of the review page's threshold slider sends two
requests, so a drag across the slider's 50 steps would be 100 in about a second: the page asks only
once the slider has rested for 200 ms (`THRESHOLD_DEBOUNCE_MS` in `src/utils/routes.ts`), and the burst of 300
would hold a whole drag even without that. The zones are declared above the `server` block of the
template, because the image includes the file in nginx's `http` context.

A request's body (an uploaded CSV, up to the 26 MB nginx accepts) is passed on to the API as it arrives
(`proxy_request_buffering off`), not held in the instance's memory first; the API enforces its own 25 MB
limit. A redirect from the API (`/api/runs/` to `/api/runs`) reaches the browser as a path, because
`proxy_redirect` and `absolute_redirect off` keep the API's own host name out of it.

`src/nginxConfig.test.ts` checks the template and the Dockerfile in `npm test`: the
placeholders, the headers (the API key included), the certificate check, the rate limits and the 429 answer, the
streaming of bodies, the redirect rewriting, and the variables the image sets. It reads files; it cannot run nginx.
`scripts/check.sh frontend` also builds the runtime image and runs `nginx -t` in it, which renders the template with
the image's start-up script first, so a placeholder the script does not fill in or a directive nginx does not know
fails there (CI runs that script).
To build and run the frontend image separately, use `containers/frontend` as
the working directory:

```bash
docker build -t trustmerge-frontend .
docker run --rm -p 3000:80 --network <compose-network> trustmerge-frontend
# or forward to the deployed review app (no Docker network and no key needed: its nginx adds the key):
docker run --rm -p 3000:80 -e API_UPSTREAM=https://trustmerge-app-587577989771.us-central1.run.app trustmerge-frontend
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
are unchanged (the card's Unresolved button now reads **Mark unresolved**).

### Compared with the MS1 plan

| Change | Reason in the repo | Code |
|---|---|---|
| React 18, TypeScript, and Vite instead of Streamlit. | The plan weighed Streamlit (fast, Python only) against React (used by the course reference project, better for the MS4 review UI) and recommended Streamlit until MS3 ([plan](../../docs/plan.md), section 3). The [team guide](../../docs/TrustMerge_Team_Guide.pdf), section 11, lists keeping React as still to confirm. No reason is recorded for choosing React for MS2. | `package.json` |
| Every fused value (one company and one attribute) has a confidence from 0 to 1. An **Auto-accept threshold** slider (0.50 to 1.00; it starts at the run's own default, the threshold fusion's decisions used, or 0.75 for runs that record none, and **Reset to <that value>** returns to it; a hint under the slider says where the default comes from and that moving the slider is a what-if) splits values into auto-accepted, needs review, and no source value (the API's `unresolved` status: no source gives a value, so the count does not change with the threshold; a reviewer's own unresolved decision keeps that name). The queue holds the values below the threshold instead of rows where sources disagree. | The project goal is "Values above a threshold are accepted automatically. The rest go to a reviewer" ([README](../../README.md)), and the plan's MS3 roadmap has the three-way decision "accept if conf ≥ t; unresolved if no valid candidate or top probability below a floor; otherwise review" ([plan](../../docs/plan.md), section 7). No reason is recorded for building this queue in MS2 instead of the planned disagreement queue. Confidence is source agreement, smoothed "so that one source cannot look certain". P1's own resolver confidence is not reused because it reports 1.0 for most choices, including a wrong merge ([API README](../api/README.md), "How confidence works in MS2"). | `src/pages/ReviewPage.tsx`, `src/components/TriageBar.tsx` |
| Loaded sources keep a static mapping, labelled **Reference columns**. A source that a run added through the upload pipeline shows its own columns and the mapping it ran with instead (from the run summary). An uploaded CSV also gets a suggested mapping from the API (`POST /api/sources/preview`); the preview stores nothing. | The static mapping follows the plan, and the page says the reference examples "do not show this run’s rows". No reason is recorded for adding the upload preview. | `src/data/sourceCatalog.ts`, `src/components/SourceUpload.tsx` |

### Compared with the 2026-10-18 design

| Change | Reason in the repo | Code |
|---|---|---|
| Sources: **Review this run** opens an existing run. A CSV preview can also open **Run the pipeline with this file**, and **One company** starts the same queued flow. | MS4 adds the job API and worker queue. | `src/pages/SourcesPage.tsx`, `src/pages/NewJobPage.tsx` |
| Sources: a **Run** selector, record counts from the selected run, and a collapsed **Run details and benchmark accuracy** section. The design showed one fixed set of sources with counts from the raw files. | The API serves several runs (`GET /api/runs`), including the bundled sample, so the page has to pick one. No reason is recorded for collapsing the run details. | `src/pages/SourcesPage.tsx` |
| Sources: a real file choice (button or drag and drop) that the API profiles, titled **Preview another source (CSV)**, replaces the design's canned **Try a raw MaDI file** previews. | The design notes that uploading "needs the TrustMerge API, which this mock-up does not call". | `src/components/SourceUpload.tsx` |
| Review and Export: decisions are saved through the API instead of browser storage, and there is no **Clear decisions** button. | MS2 asks for back-end interaction, and the plan has a `POST /decisions` log ([plan](../../docs/plan.md), sections 1 and 3). The API's decision log is append-only and has no delete endpoint ([API README](../api/README.md)). | `src/pages/ReviewPage.tsx` |
| The threshold lives in the URL (`?threshold=`) instead of browser storage. | "So every screen, link and browser refresh agrees on them without a global store." | `src/utils/routes.ts` |
| Review: **Same company** and the disabled **Split record (MS3)** became **Dismiss warning for now**, with a note that dismissing does not confirm or change the matched records. | No reason is recorded; the API has no endpoint that confirms or splits a match ([API README](../api/README.md), "Endpoints"). Commit `aa18eca`, "Address frontend review findings and preserve normalized value provenance", which has no message body, replaced **Same company**; the app never had **Split record (MS3)**. | `src/components/CellReview.tsx` |
| Review: an optional note, record details (sources with a value, matched cluster), keyboard shortcuts (off by default, since a stray key records a decision in the shared log; a checkbox in the shortcuts panel turns them on), and the raw value under a formatted one (a key-people list shows as names). The note, the record details, and a line saying what the confidence is based on sit in a collapsed **Note and record details** section; how many sources provide a value is in the visible Evidence block. | The note, record details, shortcuts, and raw value were in the app before the redesign. Commit `3a772fd` moved the note and record details into the collapsed section and added the confidence-basis line. No reason is recorded for either. | `src/components/CellReview.tsx`, `src/pages/ReviewPage.tsx` |
| Export: **Highlight** dims the other statuses and keeps every record, where the design's **Show** filter hid records without a matching value. The company search and 50-row pages were kept from before the redesign. | No reason is recorded. | `src/pages/ExportPage.tsx` |
| Export: the provenance summary has an **Evidence and decision history** section (candidate values, links to source records, earlier decisions and notes), and the download buttons fetch the CSV with provenance and the decision log from the API. | The plan includes an `export.csv` endpoint ([plan](../../docs/plan.md), section 3). No reason is recorded for the expanded provenance. | `src/components/ProvenancePanel.tsx`, `src/pages/ExportPage.tsx` |
