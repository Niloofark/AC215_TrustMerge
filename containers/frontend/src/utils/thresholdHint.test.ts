import { describe, expect, it } from "vitest";
import { thresholdHint, WHAT_IF_HINT } from "./thresholdHint";

describe("thresholdHint", () => {
  const GENERIC =
    "fusion picks a run's threshold on its validation companies, for the run's error tolerance; a run saved without one uses the API's default. A validation result, not a guarantee.";

  it("gives one truthful text, with the real value, for a run whose default is below 1", () => {
    expect(thresholdHint({ default_threshold: 0.9571906453635743 })).toBe(`Default 0.957: ${GENERIC}`);
    expect(thresholdHint({ default_threshold: 0.75 })).toBe(`Default 0.75: ${GENERIC}`);
    expect(thresholdHint({ default_threshold: 0.8 })).toBe(`Default 0.80: ${GENERIC}`);
  });

  it("does not promise a confidence level, a fixed error rate or the API's default value", () => {
    const hint = thresholdHint({ default_threshold: 0.9 });
    expect(hint).not.toMatch(/95%|5%|sure|0\.75/);
    expect(hint).toMatch(/not a guarantee/);
  });

  it("says a default of 1 means fusion found no threshold within the tolerance, so nothing is accepted automatically", () => {
    expect(thresholdHint({ default_threshold: 1 })).toBe(
      "Run default 1.00: fusion found no threshold that met the run's error tolerance, so the run accepts nothing automatically.",
    );
  });

  it("says the slider is a what-if that leaves the saved run alone", () => {
    expect(WHAT_IF_HINT).toBe(
      "Moving the slider is a what-if: the counts, queue and export use it; the saved run does not change.",
    );
  });
});
