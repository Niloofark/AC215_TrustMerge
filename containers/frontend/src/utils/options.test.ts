import { describe, expect, it } from "vitest";
import { agreeingSources, isBroadLabel, isCombined, isMixed, optionBacking } from "./options";

describe("optionBacking", () => {
  it("shows the API's share and how many of the cell's sources give an option", () => {
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes"], support: 2, share: 2 / 3 }, 3)).toEqual({
      label: "dbpedia, forbes",
      share: 2 / 3,
      count: "2 of 3",
      note: null,
    });
    // a fused value that no source gives and none is credited for, such as an aggregate
    expect(optionBacking("industry", { sources: [], support: 0, share: 0 }, 2)).toEqual({
      label: "no source",
      share: 0,
      count: "0 of 2",
      note: null,
    });
    expect(optionBacking("keypeople", { sources: [], support: 0, share: 0 }, 2)).toEqual({
      label: "no source",
      share: 0,
      count: "0 of 2",
      note: null,
    });
  });

  it("takes the share from the API instead of working it out again", () => {
    expect(optionBacking("industry", { sources: ["dbpedia"], support: 1, share: 0.4 }, 2).share).toBe(0.4);
  });

  it("names the sources of a combined key-people list without a count, since each backs it by construction", () => {
    expect(optionBacking("keypeople", { sources: ["dbpedia", "fullcontact"], support: 0, share: 0 }, 2)).toEqual({
      label: "merges the dbpedia and fullcontact lists",
      share: null,
      count: null,
      note: "No source gives this list whole",
    });
    expect(optionBacking("keypeople", { sources: ["dbpedia", "forbes", "fullcontact"], support: 0, share: 0 }, 3).label).toBe(
      "merges the dbpedia, forbes and fullcontact lists",
    );
  });

  it("calls a credited source with support 0 on any other attribute a broader label, not a combined list", () => {
    expect(optionBacking("industry", { sources: ["dbpedia"], support: 0, share: 0 }, 1)).toEqual({
      label: "mapped from dbpedia's broader label",
      share: null,
      count: null,
      note: "dbpedia's label is broad; fusion maps it to this value, so it doesn't count as agreement",
    });
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes"], support: 0, share: 0 }, 2)).toMatchObject({
      label: "mapped from dbpedia's and forbes's broader labels",
      note: "The labels from dbpedia, forbes are broad; fusion maps them to this value, so they don't count as agreement",
    });
  });

  it("says how many sources agree when a broad label shares an option with a source that states the value", () => {
    // dbpedia's "Telecommunication" is mapped; forbes states the GICS name itself, so only forbes agrees
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes"], support: 1, share: 0.5 }, 2)).toEqual({
      label: "dbpedia, forbes · 1 via a broader label",
      share: 0.5,
      count: "1 of 2",
      note: "1 of 2 sources agree; 1 more gives a broad label that fusion maps to this value",
    });
    expect(optionBacking("industry", { sources: ["dbpedia", "forbes", "yahoo"], support: 1, share: 1 / 3 }, 3)).toEqual({
      label: "dbpedia, forbes, yahoo · 2 via broader labels",
      share: 1 / 3,
      count: "1 of 3",
      note: "1 of 3 sources agree; 2 more give broad labels that fusion maps to this value",
    });
  });

  it("leaves a normal option, whose support equals its sources, as it was", () => {
    for (const [sources, nSources] of [
      [["dbpedia"], 1],
      [["dbpedia"], 3],
      [["dbpedia", "forbes"], 2],
      [["dbpedia", "forbes"], 3],
      [["dbpedia", "forbes", "yahoo"], 3],
    ] as const) {
      expect(
        optionBacking("industry", { sources: [...sources], support: sources.length, share: sources.length / nSources }, nSources),
      ).toEqual({
        label: sources.join(", "),
        share: sources.length / nSources,
        count: `${sources.length} of ${nSources}`,
        note: null,
      });
    }
  });

  it("never counts more sources than the cell has", () => {
    expect(optionBacking("industry", { sources: ["dbpedia"], support: 2, share: 1 }, 1).count).toBe("1 of 1");
  });
});

describe("isMixed and agreeingSources", () => {
  it("is mixed when some sources agree and others are only credited, on any attribute but key people", () => {
    expect(isMixed("industry", { sources: ["dbpedia", "forbes"], support: 1 })).toBe(true);
    expect(agreeingSources({ sources: ["dbpedia", "forbes"], support: 1 })).toBe(1);
    expect(isMixed("keypeople", { sources: ["dbpedia", "forbes"], support: 1 })).toBe(false);
  });

  it("is not mixed for a normal, broad-only, combined or sourceless option", () => {
    expect(isMixed("industry", { sources: ["dbpedia", "forbes"], support: 2 })).toBe(false);
    expect(isMixed("industry", { sources: ["dbpedia"], support: 0 })).toBe(false);
    expect(isMixed("industry", { sources: [], support: 0 })).toBe(false);
    expect(agreeingSources({ sources: ["dbpedia"], support: 2 })).toBe(1);
    expect(agreeingSources({ sources: [], support: 0 })).toBe(0);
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
