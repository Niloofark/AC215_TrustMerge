import { describe, expect, it } from "vitest";
import { columnsForSource, referenceForSource } from "./sourceCatalog";

describe("referenceForSource", () => {
  it.each([
    ["forbes", "forbes_url", "company"],
    ["dbpedia", "entity_uri", "org_name"],
    ["fullcontact", "Attribute_1", "Attribute_2"],
  ])("resolves %s names and CSV filenames without regard to case", (name, idColumn, nameColumn) => {
    for (const input of [name, name.toUpperCase(), `${name}.csv`, `${name.toUpperCase()}.CsV`]) {
      expect(referenceForSource(input)).toEqual(expect.arrayContaining([
        expect.objectContaining({ name: idColumn, attribute: "id" }),
        expect.objectContaining({ name: nameColumn, attribute: "name" }),
      ]));
    }
  });

  it.each(["", "unknown", "unknown.csv", "forbes.csv.backup", "forbes.csv.csv", "forbesXcsv", "folder/forbes.csv"])(
    "has no reference metadata for an unrecognized source %j",
    (name) => expect(referenceForSource(name)).toBeUndefined(),
  );

  it.each(["constructor", "constructor.csv", "CONSTRUCTOR.CSV", "__proto__", "__proto__.CSV", "toString"])(
    "does not expose inherited object properties through %j",
    (name) => expect(referenceForSource(name)).toBeUndefined(),
  );
});

describe("columnsForSource", () => {
  it("shows the columns a run's added source was uploaded with, and the bundled reference otherwise", () => {
    const added = { name: "sample_upload", n_records: 10, columns: [{ name: "ref", attribute: "id" }, { name: "ceo", attribute: "keypeople" }] };
    expect(columnsForSource(added)).toEqual([
      { name: "ref", attribute: "id", examples: [] },
      { name: "ceo", attribute: "keypeople", examples: [] },
    ]);
    expect(columnsForSource({ name: "forbes", n_records: 2000, columns: null })).toBe(referenceForSource("forbes"));
    expect(columnsForSource({ name: "unknown", n_records: 3, columns: null })).toBeUndefined();
    // A mapping with no rows for the source says nothing: fall back as if there were none
    expect(columnsForSource({ name: "forbes", n_records: 2000, columns: [] })).toBe(referenceForSource("forbes"));
    expect(columnsForSource({ name: "unknown", n_records: 3, columns: [] })).toBeUndefined();
  });
});
