# TrustMerge MCP

This server lets Claude Desktop read company text, start a TrustMerge update after the user confirms it, and show the fused record. It never writes to a CRM and cannot prove the user confirmed.

Build it with `docker build --target runtime -t trustmerge-mcp containers/mcp`.

Claude Desktop runs `docker run -i --rm --network trustmerge_default -e TM_API_URL=http://api:9000 trustmerge-mcp`. Use `<project>_default` for another Compose project. There is no arm64 dev shell for MCP.

```json
{"mcpServers":{"trustmerge":{"command":"docker","args":["run","-i","--rm","--network","trustmerge_default","-e","TM_API_URL=http://api:9000","trustmerge-mcp"]}}}
```

| Setting | Default |
| --- | --- |
| `TM_API_URL` | `http://localhost:9000` |
| `TM_API_KEY` | unset |
| `TM_API_CLOUD_RUN_AUDIENCE` | unset; when set to the exact HTTPS `TM_API_URL` service origin, use the MCP service identity to send a Google ID token to Cloud Run |
| `TM_APP_URL` | `http://localhost:3000` |

Set `TM_APP_URL` to an empty value when no browser app can accept the generated review link. The tool results then
return `job_url: null`; leaving the variable unset keeps the existing local link.

For local use, the HTTP transport binds to loopback by default. Hosts that support MCP Apps show the company card for extracted fields and job status. Review the fields and quotes before confirming the update. In chat, Claude asks for the same confirmation. A repeat request uses the same idempotency key.

Upload the skill by running `cd containers/mcp/skill && zip -r trustmerge-company-update.zip trustmerge-company-update`, then Customize → Skills → + → Create skill → Upload a skill. For the demo, paste the fixture, check the values and confirm in chat. Claude checks the job until the record is ready. After you review the record and conflicts, you can approve the CRM hand-off. With no CRM connected, Claude says so and stops.

The company card loads its script from unpkg and needs internet. Its buttons let you confirm an update and approve a later CRM hand-off.

Run the widget harness with `node --test containers/mcp/tests/unit/widget_harness.test.mjs`. It uses Node's built-in test runner and no npm package.

From `containers/mcp`, run `uv run python e2e_check.py` to test stdio with the fake API.

Run the live MS4 check from the repo root once the extraction API is in your checkout. Use the stack lock and image tag override from the MS4 test plan. Set `GOOGLE_APPLICATION_CREDENTIALS` to the test service account's key file. If the API uses a key, set `TM_API_KEY` too.

```bash
export COMPOSE_PROJECT_NAME=tm-ms4-mcp TM_API_PORT=9108 TM_WEB_PORT=3108
TM_EXTRACT_ENABLED=true TM_EXTRACT_KEY_FILE="$GOOGLE_APPLICATION_CREDENTIALS" TM_JOBS_ENABLED=true scripts/app.sh up
docker build --target runtime -t trustmerge-mcp containers/mcp
(cd containers/mcp && uv run python e2e_check.py --live --network tm-ms4-mcp_default)
docker compose stop
```

The check sends the Air Canada fixture to Gemini. It starts one update if the company and revenue match and the result leaves out the planted text. It waits up to 15 minutes for the record. `docker compose stop` keeps the record for follow-up checks.

## Caller checks on GKE

MCP runs on GKE, where the HTTP transport checks callers itself at `/mcp`. Local stdio is unaffected: it ignores
every HTTP-only setting below.

The two Cloud Run deployments cannot run this image. Both bind `0.0.0.0` and list a `run.app` host without
`TM_MCP_AUTH`, so the server refuses to start:

- the `trustmerge-mcp` service in `infra/cloud-run/workloads`, created when `enableRuntime` is on;
- `trustmerge-mcp-staging` from `scripts/deploy.sh mcp`.

Leave both on the image they run now, and do not redeploy either with this image before the GKE cutover. The
migration's join step reconciles them: it removes `deploy.sh mcp` and moves MCP to GKE.

| Setting | Meaning |
| --- | --- |
| `TM_MCP_AUTH` | `google` checks a Google ID token on every request; unset or `none` turns the check off |
| `TM_MCP_AUDIENCES` | comma-separated `aud` values to accept, such as `https://mcp.<domain>` |
| `TM_MCP_ALLOWED_PRINCIPALS` | comma-separated bare caller emails, compared without case; omit `user:` and `serviceAccount:` and list people individually rather than using `group:` |

A client sends `Authorization: Bearer <Google ID token>`. The server checks the signature, expiry and Google
issuer, then the audience, a verified email and the allowlist. Anything else gets 401. `GET /healthz` returns
200 without a token, for the load balancer; other methods on `/healthz` need a token like `/mcp`. Service-account callers must request an ID token with the email
claim (`gcloud auth print-identity-token --include-email` or `format=full` on the metadata server); otherwise they get 401.

Google's signing certificates are cached for their `max-age` (300 s if absent, at least 60 s). Once that ends, requests
keep using the cached certificates while one background refresh runs. A failed refresh waits 30 s before the next
try, and expired certificates stay usable for at most 1 hour; after that every request gets 401 until a refresh
succeeds. A token with an unknown key ID waits for a refresh, at most once a minute.

Set `TM_MCP_ALLOWED_HOSTS` to a comma-separated list of accepted hosts and `TM_MCP_ALLOWED_ORIGINS` for browser
origins that need access. `--host` sets the bind address; it defaults to `TM_MCP_HOST`, then `127.0.0.1`. On GKE,
set `TM_MCP_HOST` from the pod IP (`fieldRef: status.podIP`). Loopback means `localhost` or a loopback IP
(`127.0.0.0/8`, `::1`). Without `TM_MCP_AUTH=google`, the HTTP server does not start when it binds to any other
address or lists any other host. It also does not start when `google` is set with either list empty. These
errors print a usage message and exit with status 2.
