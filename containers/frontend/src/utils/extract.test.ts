import { describe, expect, it } from "vitest";
import { entryFromExtract, evidenceFor, isPlainNumber } from "./extract";

const response = {
  suggested_id: "web-0123456789",
  fields: [
    { field: "name" as const, value: "Acme", quote: "Acme was founded in 2001.", start: 0, end: 4, number: null },
    { field: "assets" as const, value: "$1.2 billion", number: "1200000000", quote: "Acme has $1.2 billion in assets.", start: 0, end: 36 },
  ],
  dropped: [{ field: "country" as const, reason: "empty" as const }],
  model: "test-model",
  text_chars: 36,
};

describe("extract helpers", () => {
  it("fills the existing entry fields, using plain numbers where the server provides one", () => {
    expect(entryFromExtract(response)).toMatchObject({ id: "web-0123456789", name: "Acme", assets: "1200000000" });
  });

  it("keeps the quoted source value separate from editable fields", () => {
    expect(evidenceFor(response).assets).toEqual({ value: "$1.2 billion", number: "1200000000", quote: "Acme has $1.2 billion in assets." });
  });

  it("does not fill a plain-looking amount without a supported number", () => {
    const result = {
      ...response,
      fields: [...response.fields, {
        field: "revenue" as const, value: "500", number: null, quote: "Revenue was CAD 500.", start: 0, end: 20,
      }],
    };
    expect(entryFromExtract(result).revenue).toBe("");
    expect(evidenceFor(result).revenue).toEqual({ value: "500", quote: "Revenue was CAD 500.", number: null });
  });

  it("accepts only a plain number after display commas are removed", () => {
    expect(isPlainNumber("2,100,000,000")).toBe(true);
    expect(isPlainNumber("12.5")).toBe(true);
    expect(isPlainNumber("$2.1 billion")).toBe(false);
    expect(isPlainNumber("")).toBe(false);
  });
});
