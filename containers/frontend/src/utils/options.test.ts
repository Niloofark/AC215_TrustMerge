import { describe, expect, it } from "vitest";
import { optionBacking } from "./options";

describe("optionBacking", () => {
  it("shows the share of sources that give an option", () => {
    expect(optionBacking({ sources: ["dbpedia", "forbes"], support: 2 }, 3)).toEqual({
      label: "dbpedia, forbes",
      share: 2 / 3,
    });
    // a fused value that no source gives and none is credited for, such as an aggregate
    expect(optionBacking({ sources: [], support: 0 }, 2)).toEqual({ label: "no source", share: 0 });
  });

  it("names the sources of a combined list without a share, since each backs it by construction", () => {
    expect(optionBacking({ sources: ["dbpedia", "fullcontact"], support: 0 }, 2)).toEqual({
      label: "combines dbpedia, fullcontact",
      share: null,
    });
  });
});
