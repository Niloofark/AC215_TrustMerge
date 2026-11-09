import { describe, expect, it } from "vitest";
import { parseThreshold, runPagePath, sourcesPath } from "./routes";

describe("parseThreshold", () => {
  it("accepts numbers inside the slider range", () => {
    expect(parseThreshold("0.80")).toBe(0.8);
    expect(parseThreshold("0.5")).toBe(0.5);
    expect(parseThreshold("0.99")).toBe(0.99); // a calibrated run's threshold can be this high
  });

  it("falls back to the run default for missing or invalid input", () => {
    expect(parseThreshold(null)).toBeUndefined();
    expect(parseThreshold("")).toBeUndefined();
    expect(parseThreshold("high")).toBeUndefined();
    expect(parseThreshold("1.5")).toBeUndefined();
    expect(parseThreshold("0.3")).toBeUndefined(); // below the slider, so the thumb could not show it
    expect(parseThreshold("0.995")).toBeUndefined(); // above the slider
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
