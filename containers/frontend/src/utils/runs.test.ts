import { describe, expect, it } from "vitest";
import { defaultRun, runLabel } from "./runs";

const sample = { run_id: "p1_sample", method: "P1 sample", created_at: null, is_sample: true };
const stored = { run_id: "p1_stored", method: "P1 (MaDI-Bench stored output)", created_at: "2026-10-12T20:19:21+00:00", is_sample: false };
const older = { run_id: "20261019-1742_tuned_validation_gold", method: "Fusion tuned rules", created_at: "2026-10-19T17:42:24+00:00", is_sample: false };
const newer = { run_id: "20261020-2100_tuned_validation_pipeline", method: "Fusion tuned rules", created_at: "2026-10-20T21:00:05+00:00", is_sample: false };

describe("defaultRun", () => {
  it("opens the newest pipeline run, whatever the list order", () => {
    // The API lists the sample first, then folders alphabetically.
    expect(defaultRun([sample, older, newer, stored])).toBe(newer);
    expect(defaultRun([sample, stored, older])).toBe(older);
  });

  it("falls back to the sample, and to list order without dates", () => {
    expect(defaultRun([sample])).toBe(sample);
    expect(defaultRun([])).toBeUndefined();
    expect(defaultRun(undefined)).toBeUndefined();
    const undated = { ...older, created_at: null };
    expect(defaultRun([sample, undated, { ...newer, created_at: "not a date" }])).toBe(undated);
  });
});

describe("runLabel", () => {
  it("names the run so fusion runs with the same method differ", () => {
    expect(runLabel(newer)).toBe("Fusion tuned rules · 20261020-2100_tuned_validation_pipeline");
    expect(runLabel(sample)).toBe("P1 sample · p1_sample (sample)");
  });
});
