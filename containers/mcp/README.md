# TrustMerge MCP

This server lets Claude Desktop read company text, start a TrustMerge update after the user confirms it, and show the fused record. It never writes to a CRM and cannot prove the user confirmed.

Build it with `docker build --target runtime -t trustmerge-mcp containers/mcp`.

Claude Desktop runs `docker run -i --rm --network trustmerge_default -e TM_API_URL=http://api:9000 trustmerge-mcp`. Use `<project>_default` for another Compose project. The card loads its script from unpkg, so the demo needs internet. There is no arm64 dev shell for MCP.

```json
{"mcpServers":{"trustmerge":{"command":"docker","args":["run","-i","--rm","--network","trustmerge_default","-e","TM_API_URL=http://api:9000","trustmerge-mcp"]}}}
```

| Setting | Default |
| --- | --- |
| `TM_API_URL` | `http://localhost:9000` |
| `TM_API_KEY` | unset |
| `TM_APP_URL` | `http://localhost:3000` |

The HTTP transport is local-only. In the card, Confirm directly submits the validated fields to TrustMerge and tells chat only the job id. Without a card, Claude waits for a chat confirmation before calling `update_company`. Do not do both. A repeated request uses the same idempotency key; a conflicting reuse is safely refused by the API.

Upload the skill by running `cd containers/mcp/skill && zip -r trustmerge-company-update.zip trustmerge-company-update`, then Customize → Skills → + → Create skill → Upload a skill. For the demo, paste the fixture, press Confirm (and Allow or Send if asked), wait for the card, then press Approve for CRM. With no CRM connected, Claude says so and stops.

MS5 will add GKE, OAuth, and MCP SDK 2.x.

Run the widget harness with `node --test containers/mcp/tests/widget_harness.test.mjs`. It uses Node's built-in test runner and no npm package.

From `containers/mcp`, run `uv run python e2e_check.py` to test stdio with the fake API. For the live MS4 check, first start the test stack with extraction and jobs enabled. Then run `uv run python e2e_check.py --live --network tm-ms4-mcp_default`. The live check sends the Air Canada fixture to Gemini. It starts one update if the company and revenue match the fixture, then waits up to 15 minutes for the record. If the test API uses a key, set `TM_API_KEY` in the environment before running the check.
