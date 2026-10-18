import { describe, expect, it } from "vitest";
import type { RecordOut } from "../api/client";
import { defaultProvenanceCell } from "./provenance";

function record(id: string, values: Record<string, string>): RecordOut {
  return {
    entity_key: id,
    cluster_id: id,
    name: id,
    sources: [],
    cells: Object.fromEntries(Object.entries(values).map(([name, value]) => [name, {
      cell_id: `${id}.${name}`,
      value,
      status: value.trim() ? "auto_accepted" : "unresolved",
      confidence: null,
    }])),
  };
}

describe("defaultProvenanceCell", () => {
  it("uses displayed schema order instead of a hardcoded attribute or object order", () => {
    const company = record("a", { founded: "1990", name: "Acme", country: "Canada" });
    expect(defaultProvenanceCell([company], ["country", "name", "founded"])?.cell_id).toBe("a.country");
    expect(defaultProvenanceCell([company], ["name", "country", "founded"])?.cell_id).toBe("a.name");
  });

  it("skips absent and empty cells to find a meaningful value in table order", () => {
    const rows = [record("a", { name: " ", revenue: "" }), record("b", { name: "", revenue: "0" })];
    expect(defaultProvenanceCell(rows, ["country", "name", "revenue"])?.cell_id).toBe("b.revenue");
  });

  it("still exposes provenance for an all-empty record", () => {
    expect(defaultProvenanceCell([record("a", { name: "", country: "" })], ["country", "name"])?.cell_id).toBe("a.country");
  });

  it("uses a deterministic fallback before schema loads and handles no records", () => {
    expect(defaultProvenanceCell([record("a", { name: "Acme", country: "Canada" })], [])?.cell_id).toBe("a.country");
    expect(defaultProvenanceCell([], ["name"])).toBeUndefined();
    expect(defaultProvenanceCell([record("a", {})], ["name"])).toBeUndefined();
  });
});
