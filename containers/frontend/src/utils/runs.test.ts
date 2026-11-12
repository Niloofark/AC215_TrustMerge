import { describe, expect, it } from "vitest";
import { defaultRun, runLabel, runTitle } from "./runs";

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

  it("never opens a run that added a source through the upload pipeline", () => {
    // Anyone with the API's URL can add a source; such a run must not become what every visitor sees first
    const upload = { run_id: "upload-20261111-153012-ab12", method: "Fusion calibrated", created_at: "2026-11-11T15:45:00+00:00", is_sample: false };
    expect(defaultRun([sample, older, newer, upload])).toBe(newer);
    expect(defaultRun([sample, upload])).toBe(sample);
    expect(defaultRun([upload])).toBe(upload);
  });

  it("falls back to the sample, and to list order without dates", () => {
    expect(defaultRun([sample])).toBe(sample);
    expect(defaultRun([])).toBeUndefined();
    expect(defaultRun(undefined)).toBeUndefined();
    const undated = { ...older, created_at: null };
    expect(defaultRun([sample, undated, { ...newer, created_at: "not a date" }])).toBe(undated);
  });
});

describe("runs that added a source", () => {
  const added = { run_id: "20261111-1530_calibrated_validation_pipeline", method: "Fusion calibrated", created_at: "2026-11-11T15:45:00+00:00", is_sample: false, added_source: "acme", started_from: "app" as const };

  it("never opens one by default, whatever its run ID", () => {
    expect(defaultRun([sample, older, newer, added])).toBe(newer);
  });

  it("labels them with the source they added and where they were started", () => {
    expect(runLabel(added)).toBe("Fusion calibrated · adds acme (from the app)");
    expect(runLabel({ ...added, started_from: "terminal" as const })).toBe("Fusion calibrated · adds acme");
  });
});

describe("runLabel", () => {
  it("names the run by its method, which carries the time, and keeps the run id out of the text", () => {
    expect(runLabel(newer)).toBe("Fusion tuned rules");
    expect(runLabel(sample)).toBe("P1 sample (sample)");
  });

  it("puts the run id in the option's title instead", () => {
    expect(runTitle(newer)).toBe("20261020-2100_tuned_validation_pipeline");
  });
});
