import { describe, expect, it } from "vitest";
import { thresholdHint, WHAT_IF_HINT } from "./thresholdHint";

describe("thresholdHint", () => {
  it("explains a model run's calibrated threshold with its real value", () => {
    expect(thresholdHint({ confidence_source: "model", default_threshold: 0.9571906453635743 })).toBe(
      "Run default 0.957: chosen on validation data so that we are 95% sure at most 5% of auto-accepted values are wrong.",
    );
  });

  it("calls the threshold of an agreement-scored run the API's default, with its real value", () => {
    expect(thresholdHint({ confidence_source: "agreement", default_threshold: 0.75 })).toBe(
      "Default 0.75: the API's default for runs without a calibrated model.",
    );
    expect(thresholdHint({ confidence_source: "agreement", default_threshold: 0.8 })).toBe(
      "Default 0.80: the API's default for runs without a calibrated model.",
    );
  });

  it("does not call a threshold of 1 chosen on validation data or the API's default", () => {
    for (const confidence_source of ["model", "agreement"] as const) {
      const hint = thresholdHint({ confidence_source, default_threshold: 1 });
      expect(hint).toBe("Run default 1.00: fusion found no threshold that met the run's error tolerance, so the run accepts nothing automatically.");
    }
  });

  it("says the slider is a what-if that leaves the saved run alone", () => {
    expect(WHAT_IF_HINT).toBe(
      "Moving the slider is a what-if: the counts, queue and export use it; the saved run does not change.",
    );
  });
});
