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

For local use, the HTTP transport binds to loopback by default. In MS4, the tools answer in chat. Claude shows the fields and quotes, then waits for your confirmation before calling `update_company`. A repeated request uses the same idempotency key; a conflicting reuse is safely refused by the API.

Upload the skill by running `cd containers/mcp/skill && zip -r trustmerge-company-update.zip trustmerge-company-update`, then Customize → Skills → + → Create skill → Upload a skill. For the demo, paste the fixture, check the values and confirm in chat. Claude checks the job until the record is ready. After you review the record and conflicts, you can approve the CRM hand-off. With no CRM connected, Claude says so and stops.

The company card stays in the repo for MS5. The card loads its script from unpkg and needs internet. The planned MS5 work includes GKE, OAuth, and MCP SDK 2.x.

Run the widget harness with `node --test containers/mcp/tests/widget_harness.test.mjs`. It uses Node's built-in test runner and no npm package.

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

## Private Cloud Run staging

Use the course project's deploy credential, with `GOOGLE_APPLICATION_CREDENTIALS` pointing to its key file outside
this repository. From the root, run `scripts/deploy.sh mcp`. It builds an x64 image and deploys
`trustmerge-mcp-staging`. The service uses Cloud Run IAM, starts on demand, and has a one-instance limit.

Use the `/mcp` URL printed by the script. An HTTP client needs Cloud Run Invoker access and a Google ID token
for the service URL. Local Claude Desktop continues to use the stdio setup above. A remote Claude connector
needs an authentication method that its client can use.

Cloud Run starts the image in Streamable HTTP mode and sets `PORT`. The deploy script allows the service's
printed hostname through `TM_MCP_ALLOWED_HOSTS`. For other HTTP deployments, this variable takes a
comma-separated list of allowed hosts. Set `TM_MCP_ALLOWED_ORIGINS` for browser origins that need access.

The staging MCP server can initialize and list its tools. The existing Cloud Run API lacks the extraction and background-job routes. A real MCP update needs an API with Gemini extraction, Redis, a worker, and shared job storage.
