import { describe, expect, it } from "vitest";
import { isBroadLabel, isCombined, optionBacking } from "./options";

describe("optionBacking", () => {
  it("shows the share of sources that give an option", () => {
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes"], support: 2 }, 3)).toEqual({
      label: "dbpedia, forbes",
      share: 2 / 3,
      note: null,
    });
    // a fused value that no source gives and none is credited for, such as an aggregate
    expect(optionBacking("industry", { sources: [], support: 0 }, 2)).toEqual({ label: "no source", share: 0, note: null });
    expect(optionBacking("keypeople", { sources: [], support: 0 }, 2)).toEqual({ label: "no source", share: 0, note: null });
  });

  it("names the sources of a combined key-people list without a share, since each backs it by construction", () => {
    expect(optionBacking("keypeople", { sources: ["dbpedia", "fullcontact"], support: 0 }, 2)).toEqual({
      label: "combines dbpedia, fullcontact",
      share: null,
      note: "No source gives this list whole",
    });
  });

  it("calls a credited source with support 0 on any other attribute a broad label, not a combined list", () => {
    expect(optionBacking("industry", { sources: ["dbpedia"], support: 0 }, 1)).toEqual({
      label: "dbpedia · broad label",
      share: null,
      note: "dbpedia's label is broad; fusion maps it to this value, so it doesn't count as agreement",
    });
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes"], support: 0 }, 2).note).toBe(
      "The labels from dbpedia, forbes are broad; fusion maps them to this value, so they don't count as agreement",
    );
  });
});

describe("isCombined and isBroadLabel", () => {
  const credited = { sources: ["dbpedia"], support: 0 };

  it("treats a credited option with support 0 as combined only for key people", () => {
    expect(isCombined("keypeople", credited)).toBe(true);
    expect(isBroadLabel("keypeople", credited)).toBe(false);
    expect(isCombined("industry", credited)).toBe(false);
    expect(isBroadLabel("industry", credited)).toBe(true);
  });

  it("matches neither for an option with support or without a source", () => {
    for (const attribute of ["keypeople", "industry"]) {
      expect(isCombined(attribute, { sources: ["dbpedia"], support: 1 })).toBe(false);
      expect(isBroadLabel(attribute, { sources: ["dbpedia"], support: 1 })).toBe(false);
      expect(isCombined(attribute, { sources: [], support: 0 })).toBe(false);
      expect(isBroadLabel(attribute, { sources: [], support: 0 })).toBe(false);
    }
  });
});
