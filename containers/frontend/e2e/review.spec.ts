import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

// The reviewer's main flow on the sample run bundled with the API (39 companies of MaDI-Bench P1): open the
// review queue, accept a value, see the counts change, then download the CSV with provenance.
// `scripts/check.sh e2e` gives the API a review log that is empty at app start; the API system tests add one
// decision before these tests run, so they compare counts before and after rather than expect zero.
const RUN = "p1_sample";

function reviewedCount(text: string): number {
  const match = /([\d,]+) reviewed so far/.exec(text);
  if (!match) throw new Error(`no "reviewed so far" count in: ${text}`);
  return Number(match[1].replace(/,/g, ""));
}

test("accepting a value updates the review counts", async ({ page }) => {
  await page.goto(`/runs/${RUN}/review`);
  const progress = page.getByText(/reviewed so far/);
  await expect(progress).toBeVisible();
  const before = reviewedCount(await progress.innerText());

  const detail = page.getByRole("region", { name: "Selected value" });
  const title = detail.locator("#cell-title");
  await expect(title).toBeVisible();
  const firstCell = await title.innerText();

  await detail.getByRole("button", { name: "Accept", exact: true }).click();

  // The decision is saved, the counts move by one and the next value opens.
  await expect(progress).toHaveText(new RegExp(`${before + 1} reviewed so far`));
  await expect(title).not.toHaveText(firstCell);
});

test("the export page downloads the CSV with provenance", async ({ page }) => {
  await page.goto(`/runs/${RUN}/export`);
  const downloadStarted = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download CSV with provenance" }).click();
  const download = await downloadStarted;
  expect(download.suggestedFilename()).toMatch(/\.csv$/);

  const csv = await readFile(await download.path(), "utf8");
  const [header, ...rows] = csv.trim().split(/\r?\n/);
  expect(header.split(",").slice(0, 3)).toEqual(["entity_key", "cluster_id", "member_records"]);
  expect(header).toContain("_sources");
  expect(rows.length).toBeGreaterThan(0);
  // The value accepted in the first test is in the export (the tests run in order on one review log).
  expect(csv).toContain("reviewer_accepted");
});
