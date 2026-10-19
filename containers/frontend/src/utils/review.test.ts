import { describe, expect, it } from "vitest";
import { acceptanceDecision, nameConflict } from "./review";

describe("nameConflict", () => {
  it("flags competing names supplied by sources", () => {
    expect(nameConflict({
      attribute: "name",
      options: [
        { value: "JPMorgan Chase", sources: ["forbes", "fullcontact"] },
        { value: "Chase Aircraft", sources: ["dbpedia"] },
      ],
    })).toEqual({ possibleWrongMatch: true, nameCount: 2 });
  });

  it("does not treat a synthesized fused value or a blank value as a competing name", () => {
    expect(nameConflict({
      attribute: "name",
      options: [
        { value: "Example Company", sources: ["forbes"] },
        { value: "Example Company, Inc.", sources: [] },
        { value: " \t ", sources: ["dbpedia"] },
      ],
    })).toEqual({ possibleWrongMatch: false, nameCount: 1 });
  });

  it("counts distinct nonblank names rather than duplicate evidence rows", () => {
    expect(nameConflict({
      attribute: "name",
      options: [
        { value: "Example Company", sources: ["forbes"] },
        { value: " Example Company ", sources: ["dbpedia"] },
      ],
    })).toEqual({ possibleWrongMatch: false, nameCount: 1 });
  });

  it("does not infer a wrong company match from conflicting non-name attributes", () => {
    expect(nameConflict({
      attribute: "city",
      options: [
        { value: "Boston", sources: ["forbes"] },
        { value: "New York", sources: ["dbpedia"] },
      ],
    })).toEqual({ possibleWrongMatch: false, nameCount: 0 });
  });

  it("handles missing source evidence", () => {
    expect(nameConflict({ attribute: "name", options: [] }))
      .toEqual({ possibleWrongMatch: false, nameCount: 0 });
  });
});

describe("acceptanceDecision", () => {
  it("records None supported as unresolved, keeping the reviewer's note", () => {
    expect(acceptanceDecision(null, "Neither source is supported by the evidence."))
      .toEqual({ action: "unresolved", value: null, note: "Neither source is supported by the evidence." });
  });

  it("accepts the exact chosen source value without rewriting it", () => {
    expect(acceptanceDecision(" Example Company ", "Verified the source"))
      .toEqual({ action: "accept", value: " Example Company ", note: "Verified the source" });
  });

  it.each(["", " ", "\n\t"])("rejects blank candidate %j instead of treating it as None supported", (value) => {
    expect(acceptanceDecision(value, "")).toBeNull();
  });

  it.each(["0", "None supported", "__none_supported__"])("keeps literal source value %j separate from the None choice", (value) => {
    expect(acceptanceDecision(value, "")).toEqual({ action: "accept", value, note: "" });
  });
});
