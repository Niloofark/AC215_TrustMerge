import { describe, expect, it } from "vitest";
import { STATUS_INFO, STATUS_ORDER, actionLabel, fusionDecisionLabel } from "./status";

describe("status mapping", () => {
  it("labels every API status", () => {
    expect(STATUS_ORDER.map((status) => STATUS_INFO[status].label)).toEqual([
      "Auto-accepted",
      "Needs review",
      "No source value",
      "Accepted by reviewer",
      "Edited by reviewer",
      "Marked unresolved by reviewer",
    ]);
  });

  it("groups statuses into the four visual treatments", () => {
    expect(STATUS_ORDER.map((status) => STATUS_INFO[status].tone)).toEqual([
      "auto",
      "review",
      "unresolved",
      "reviewer",
      "reviewer",
      "reviewer",
    ]);
  });

  it("names decision actions in the past tense used by the log", () => {
    expect(actionLabel("accept")).toBe("Accepted");
    expect(actionLabel("edit")).toBe("Edited");
    expect(actionLabel("unresolved")).toBe("Marked unresolved");
  });
});

describe("fusionDecisionLabel", () => {
  it("names the run's own label at the time of a review", () => {
    expect(fusionDecisionLabel("accept")).toBe("auto-accepted");
    expect(fusionDecisionLabel("review")).toBe("needed review");
    expect(fusionDecisionLabel("unresolved")).toBe("had no source value");
  });
});
