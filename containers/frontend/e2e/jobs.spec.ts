import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// The job flow in a browser: a CSV or one company becomes a job, the job becomes a run, and the run opens in the review
// and export screens. `scripts/check.sh e2e` starts the app with two workers and the worker's test hooks: a source
// named `slow_me` waits 15 s in each chunk, and one named `fail_once` fails in fusion unless the job is a retry.
// The tests skip when `/api/capabilities` says jobs are off, and fail when jobs are on but not available.
const FIXTURES = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures");
const JOB_MS = 240_000; // a one-chunk job takes under a minute; the rest is queueing and a slow CI runner
const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
const COLUMNS: [column: string, target: string][] = [
  ["Company Name", "name"],
  ["Country", "country"],
  ["Industry", "industry"],
  ["Assets (bn USD)", "assets"],
  ["Revenue (bn USD)", "revenue"],
];

test.setTimeout(JOB_MS + 120_000);

test.beforeEach(async ({ request }) => {
  const response = await request.get("/api/capabilities");
  expect(response.ok()).toBe(true);
  const caps = await response.json();
  test.skip(!caps.jobs_enabled, "jobs are off on this server (TM_JOBS_ENABLED)");
  await expect.poll(async () => (await (await request.get("/api/capabilities")).json()).jobs_available, { timeout: 90_000 }).toBe(true);
});

/** Start a batch job on the 30-row upload through the API; the screens take it from there. */
async function startJob(request: APIRequestContext, source: string): Promise<string> {
  const spec = {
    source_name: source,
    mappings: [{ source_column: "Company ID", target_column: "id" }, ...COLUMNS.map(([source_column, target_column]) => ({ source_column, target_column }))],
    matching_method: "splink",
    fusion_method: "tuned",
  };
  const response = await request.post("/api/jobs/batch", {
    multipart: {
      file: { name: "upload_30.csv", mimeType: "text/csv", buffer: await readFile(path.join(FIXTURES, "upload_30.csv")) },
      spec: JSON.stringify(spec),
    },
    headers: { "Idempotency-Key": randomUUID() },
  });
  expect(response.status()).toBe(201);
  return (await response.json()).job_id;
}

const runReady = (page: Page) => page.getByText("The run is ready.");

/** Wait for the job page to say the run is ready, open the run, and return its id. */
async function openRun(page: Page): Promise<string> {
  await expect(runReady(page)).toBeVisible({ timeout: JOB_MS });
  await page.getByRole("link", { name: "Open the run" }).click();
  await expect(page).toHaveURL(/\/runs\/upload-[^/]+\/review$/);
  return new URL(page.url()).pathname.split("/")[2];
}

/** Accept the value that is open in the review queue, and wait for the reviewed count to go up by one. */
async function accept(page: Page): Promise<void> {
  const progress = page.getByText(/reviewed so far/);
  await expect(progress).toBeVisible();
  const before = Number(/([\d,]+) reviewed so far/.exec(await progress.innerText())?.[1].replace(/,/g, ""));
  await page.getByRole("region", { name: "Selected value" }).getByRole("button", { name: "Accept", exact: true }).click();
  await expect(progress).toHaveText(new RegExp(`${before + 1} reviewed so far`));
}

test("a CSV upload becomes a run that can be reviewed and exported", { tag: ["@quick", "@premerge"] }, async ({ page }) => {
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(path.join(FIXTURES, "upload_30.csv"));
  await page.getByRole("link", { name: "Run the pipeline with this file" }).click();

  // The mapping form: the ID column, the other columns, a name for the new source.
  await page.getByLabel("Company ID column").selectOption("Company ID");
  for (const [column, target] of COLUMNS) await page.getByLabel(`${column} maps to`).selectOption(target);
  await page.getByLabel("Source name").fill("ui_upload");
  await page.getByRole("button", { name: "Start the job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{16}$/);

  const runId = await openRun(page);
  await accept(page);

  // The export holds the value that was accepted, and the new source is in the run.
  await page.goto(`/runs/${runId}/export`);
  const downloadStarted = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download CSV with provenance" }).click();
  const csv = await readFile(await (await downloadStarted).path(), "utf8");
  expect(csv).toContain("reviewer_accepted");
  expect(csv).toContain("ui_upload");

  // The job is in the Recent jobs list.
  await page.goto("/");
  await expect(page.getByRole("row", { name: /ui_upload.*Succeeded/ })).toBeVisible();
});

test("one company becomes a run, and an edited value is in the decision log", async ({ page, request }) => {
  await page.goto("/jobs/new?kind=company");
  await page.getByLabel("Company name (required)").fill("Zeta Quokka Holdings");
  await page.getByLabel("Country").fill("Canada");
  await page.getByLabel("Industry").fill("Software");
  await page.getByLabel("Source name").fill("ui_company");
  await page.getByRole("button", { name: "Start the job" }).click();

  const runId = await openRun(page);
  const detail = page.getByRole("region", { name: "Selected value" });
  await detail.getByRole("button", { name: "Edit", exact: true }).click();
  await detail.getByPlaceholder("Corrected value").fill("Edited In The Browser Ltd");
  await detail.getByRole("button", { name: "Save edit" }).click();
  await expect(page.getByText(/reviewed so far/)).toHaveText(/\b1 reviewed so far/);

  const log = await (await request.get(`/api/runs/${runId}/decisions`)).json();
  expect(log.map((d: { action: string; value: string }) => [d.action, d.value])).toContainEqual(["edit", "Edited In The Browser Ltd"]);
});

test("Jev matches and fuses one company through the local test service", { tag: "@premerge" }, async ({ page, request }) => {
  test.skip(process.env.TM_E2E_JEV_STUB !== "1", "Requires the full system test stack");
  const counts = async () => {
    const response = await request.get("http://jev-stub:8080/counts");
    expect(response.ok()).toBe(true);
    return await response.json() as { matching: number; fusion: number };
  };
  const before = await counts();
  await page.goto("/jobs/new?kind=company");
  await page.getByLabel("Company name (required)").fill("China Construction Bank");
  await page.getByLabel("Country").fill("China");
  await page.getByLabel("Source name").fill("ui_jev");
  for (const name of ["Matching", "Fusion"]) {
    await page.getByRole("group", { name, exact: true }).getByRole("radio", { name: /^Jev\b/ }).check();
  }
  await expect(page.getByRole("note")).toContainText("OpenRouter");
  await page.getByRole("button", { name: "Start the job" }).click();
  const runId = await openRun(page);
  const summary = await request.get(`/api/runs/${runId}`);
  expect(summary.ok()).toBe(true);
  expect(await summary.json()).toMatchObject({
    added_source: "ui_jev", started_from: "app", method: expect.stringContaining("Fusion jev"),
    counts: { auto_accepted: 0 },
  });
  const after = await counts();
  expect(after.matching).toBeGreaterThan(before.matching);
  expect(after.fusion).toBeGreaterThan(before.fusion);
});

test("a page reload during a slow job keeps showing the job", async ({ page, request }) => {
  const jobId = await startJob(request, "slow_me");
  const heading = page.getByRole("heading", { name: `Job ${jobId.slice(0, 8)}` });
  const going = page.locator(".job-summary");
  await page.goto(`/jobs/${jobId}`);
  await expect(heading).toBeVisible();
  await expect(going).toHaveText(/Waiting for a worker|Running:/);

  await page.reload();
  await expect(heading).toBeVisible();
  await expect(page.getByText("This job does not exist")).toHaveCount(0);
  await expect(going).toHaveText(/Waiting for a worker|Running:|Finished/);
  await expect(runReady(page)).toBeVisible({ timeout: JOB_MS });
});

test("a failed job says why in plain words, and Retry succeeds", async ({ page, request }) => {
  const jobId = await startJob(request, "fail_once");
  await page.goto(`/jobs/${jobId}`);
  const failure = page.getByRole("alert").filter({ hasText: "The job failed while it was fusing the records." });
  await expect(failure).toBeVisible({ timeout: JOB_MS });
  await expect(failure).toContainText("Fusing the matched records into one record per company failed.");

  await failure.getByRole("button", { name: "Retry" }).click();
  await expect(page).toHaveURL(new RegExp(`/jobs/(?!${jobId})[0-9a-f]{16}$`));
  await expect(page.getByText("Retry of")).toBeVisible();
  await expect(runReady(page)).toBeVisible({ timeout: JOB_MS });
});

test("a file over 25 MB shows the API's size message", async ({ page }) => {
  // 25 MB and 1 KB: over the API's limit but under nginx's 26 MB body limit, so the API's own answer comes back.
  const big = Buffer.alloc(MAX_UPLOAD_BYTES + 1024, "x");
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles({ name: "big.csv", mimeType: "text/csv", buffer: big });
  await expect(page.getByRole("alert")).toContainText("file larger than 25 MB");
});
