import { describe, expect, it } from "vitest";
import { parseThreshold, runPagePath, sourcesPath, withRun } from "./routes";

describe("parseThreshold", () => {
  it("accepts numbers inside the slider range", () => {
    expect(parseThreshold("0.80")).toBe(0.8);
    expect(parseThreshold("0.5")).toBe(0.5);
    expect(parseThreshold("0.99")).toBe(0.99); // a calibrated run's threshold can be this high
    expect(parseThreshold("1")).toBe(1); // the default of a run whose own decisions accept nothing
  });

  it("falls back to the run default for missing or invalid input", () => {
    expect(parseThreshold(null)).toBeUndefined();
    expect(parseThreshold("")).toBeUndefined();
    expect(parseThreshold("high")).toBeUndefined();
    expect(parseThreshold("1.5")).toBeUndefined();
    expect(parseThreshold("0.3")).toBeUndefined(); // below the slider, so the thumb could not show it
    expect(parseThreshold("1.01")).toBeUndefined(); // above the slider
  });
});

describe("paths", () => {
  it("carries the run and threshold between screens", () => {
    expect(runPagePath("p1_stored", "review", 0.8)).toBe("/runs/p1_stored/review?threshold=0.8");
    expect(runPagePath("p1_stored", "export")).toBe("/runs/p1_stored/export");
    expect(sourcesPath("p1_sample", 0.75)).toBe("/?run=p1_sample&threshold=0.75");
    expect(sourcesPath()).toBe("/");
  });
});

describe("withRun", () => {
  it("drops a threshold chosen for another run, since each run has its own default", () => {
    const next = withRun(new URLSearchParams("run=calibrated&threshold=0.96"), "tuned");
    expect(next.get("run")).toBe("tuned");
    expect(next.get("threshold")).toBeNull();
  });

  it("keeps the threshold when the run stays the same or none was selected yet", () => {
    expect(withRun(new URLSearchParams("run=tuned&threshold=0.8"), "tuned").get("threshold")).toBe("0.8");
    expect(withRun(new URLSearchParams("threshold=0.8"), "tuned").get("threshold")).toBe("0.8");
  });
});
