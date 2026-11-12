import { describe, expect, it } from "vitest";
import {
  formatAccuracy,
  formatConfidence,
  formatMoney,
  formatPercent,
  formatThreshold,
  formatValue,
  rawIfDifferent,
  shortRecordId,
} from "./format";

describe("formatMoney", () => {
  it("uses T, B, M and K suffixes with one decimal", () => {
    expect(formatMoney("3124900000000")).toBe("$3.1T");
    expect(formatMoney("105700000000")).toBe("$105.7B");
    expect(formatMoney("148700000000")).toBe("$148.7B");
    expect(formatMoney("2500000")).toBe("$2.5M");
    expect(formatMoney("1000")).toBe("$1.0K");
  });

  it("keeps small amounts whole", () => {
    expect(formatMoney("950")).toBe("$950");
  });

  it("returns empty and non-numeric input unchanged", () => {
    expect(formatMoney("")).toBe("");
    expect(formatMoney("about 5 billion")).toBe("about 5 billion");
  });
});

describe("formatValue", () => {
  it("formats only money attributes", () => {
    expect(formatValue("revenue", "121300000000")).toBe("$121.3B");
    expect(formatValue("founded", "1973-01-01")).toBe("1973-01-01");
  });

  it("offers the raw amount only when it differs from the display", () => {
    expect(rawIfDifferent("assets", "3124900000000")).toBe("3,124,900,000,000");
    expect(rawIfDifferent("city", "Beijing")).toBeUndefined();
  });

  it("shows a JSON list of names as the names joined with commas", () => {
    expect(formatValue("keypeople", '["Raphael Bemporad"]')).toBe("Raphael Bemporad");
    expect(formatValue("keypeople", '["Samuel Smith (watchmaker)", "Candace Bradshaw"]')).toBe(
      "Samuel Smith (watchmaker), Candace Bradshaw",
    );
  });

  it("leaves anything that is not a JSON list of strings as it is", () => {
    for (const raw of ["Raphael Bemporad", "[not json", '{"a": "b"}', "[1, 2]", '["a", 2]', "[]", ""]) {
      expect(formatValue("keypeople", raw)).toBe(raw);
    }
  });

  it("leaves a JSON-looking value in any other attribute as it is", () => {
    for (const attribute of ["name", "city", "industry", "country"]) {
      expect(formatValue(attribute, '["Raphael Bemporad"]')).toBe('["Raphael Bemporad"]');
    }
  });

  it("has no full value to offer for a list of names", () => {
    expect(rawIfDifferent("keypeople", '["Raphael Bemporad"]')).toBeUndefined();
  });
});

describe("formatPercent", () => {
  it("rounds to whole percent of the total", () => {
    expect(formatPercent(41, 312)).toBe("13%");
    expect(formatPercent(230, 312)).toBe("74%");
  });

  it("never shows 0% or 100% for a partial share", () => {
    expect(formatPercent(1, 312)).toBe("<1%");
    expect(formatPercent(311, 312)).toBe(">99%");
  });

  it("handles an empty total", () => {
    expect(formatPercent(0, 0)).toBe("0%");
  });
});

describe("scores and confidence", () => {
  it("shows accuracy with one decimal", () => {
    expect(formatAccuracy(0.5376562500000001)).toBe("53.8%");
  });

  it("shows confidence with two decimals, and 'none' when missing", () => {
    expect(formatConfidence(0.6667)).toBe("0.67");
    expect(formatConfidence(null)).toBe("none");
  });
});

describe("shortRecordId", () => {
  it("keeps the host and last path segment of URLs", () => {
    expect(shortRecordId("http://dbpedia.org/resource/Pixar_Canada")).toBe("dbpedia.org/…/Pixar_Canada");
    expect(shortRecordId("http://www.forbes.com/companies/air-canada/")).toBe("forbes.com/…/air-canada");
  });

  it("decodes escaped characters", () => {
    expect(shortRecordId("http://dbpedia.org/resource/Soci%C3%A9t%C3%A9_G%C3%A9n%C3%A9rale")).toBe(
      "dbpedia.org/…/Société_Générale",
    );
  });

  it("leaves ids that are not URLs alone", () => {
    expect(shortRecordId("fullcontact_142")).toBe("fullcontact_142");
  });
});

describe("formatThreshold", () => {
  it("shows two decimals for whole hundredths and three otherwise", () => {
    expect(formatThreshold(0.75)).toBe("0.75");
    expect(formatThreshold(1)).toBe("1.00");
    expect(formatThreshold(0.9571906453635743)).toBe("0.957");
    expect(formatThreshold(2 / 3)).toBe("0.667");
  });
});
