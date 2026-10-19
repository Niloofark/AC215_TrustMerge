import { describe, expect, it } from "vitest";
import { formatThreshold, reviewReason, thresholdNote } from "./threshold";

describe("formatThreshold", () => {
  it("shows two decimals, or none when the engine found no threshold", () => {
    expect(formatThreshold(0.75)).toBe("0.75");
    expect(formatThreshold(1)).toBe("1.00");
    expect(formatThreshold(null)).toBe("none");
  });
});

describe("thresholdNote", () => {
  const engine = { threshold: 1, engine_tolerance: 0.01 };

  it("names the fusion engine's tolerance when its threshold applies", () => {
    expect(thresholdNote(engine, undefined)).toBe("Fusion engine's threshold for 1% error.");
    expect(thresholdNote({ threshold: 0.6, engine_tolerance: 0.025 }, undefined)).toBe(
      "Fusion engine's threshold for 2.5% error.",
    );
  });

  it("explains that nothing is auto-accepted when no threshold meets the tolerance", () => {
    expect(thresholdNote({ threshold: null, engine_tolerance: 0.01 }, undefined)).toBe(
      "No threshold meets 1% error, so nothing is auto-accepted.",
    );
  });

  it("says nothing for a chosen threshold or the server default", () => {
    expect(thresholdNote(engine, 0.8)).toBeUndefined();
    expect(thresholdNote({ threshold: 0.75, engine_tolerance: null }, undefined)).toBeUndefined();
  });
});

describe("reviewReason", () => {
  it("compares the confidence with the threshold", () => {
    expect(reviewReason(0.5, 0.75)).toBe("Confidence 0.50 is below the auto-accept threshold 0.75.");
  });

  it("adds digits until a confidence just below the threshold no longer looks equal to it", () => {
    expect(reviewReason(0.99996, 1)).toBe("Confidence 0.99996 is below the auto-accept threshold 1.00000.");
    expect(reviewReason(0.6666, 0.6667)).toBe("Confidence 0.6666 is below the auto-accept threshold 0.6667.");
  });

  it("explains a review queue without a threshold", () => {
    expect(reviewReason(1, null)).toBe("No threshold meets the error tolerance, so every value is reviewed.");
  });
});
