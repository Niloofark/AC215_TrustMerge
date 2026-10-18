import { describe, expect, it } from "vitest";
import { clampIndex, lastPageOffset } from "./queue";

describe("clampIndex", () => {
  it("keeps the position inside the list", () => {
    expect(clampIndex(3, 10)).toBe(3);
    expect(clampIndex(49, 49)).toBe(48); // the last item of a full page was just decided
    expect(clampIndex(-1, 10)).toBe(0);
  });

  it("returns 0 for an empty list instead of -1", () => {
    expect(clampIndex(0, 0)).toBe(0);
    expect(clampIndex(5, 0)).toBe(0);
  });
});

describe("lastPageOffset", () => {
  it("finds the last page with items", () => {
    expect(lastPageOffset(101, 50)).toBe(100);
    expect(lastPageOffset(100, 50)).toBe(50); // 100 items fill pages 0 and 50 exactly
    expect(lastPageOffset(50, 50)).toBe(0);
    expect(lastPageOffset(0, 50)).toBe(0);
  });
});
