import { afterEach, describe, expect, it, vi } from "vitest";
import { loadShortcuts, saveShortcuts } from "./shortcuts";

/** A stand-in for window.localStorage; the tests run without a DOM. */
function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    items,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
  };
}

afterEach(() => vi.unstubAllGlobals());

describe("keyboard shortcut preference", () => {
  it("is off until the reviewer turns it on", () => {
    vi.stubGlobal("window", { localStorage: fakeStorage() });
    expect(loadShortcuts()).toBe(false);
  });

  it("remembers the choice, on and off", () => {
    const storage = fakeStorage();
    vi.stubGlobal("window", { localStorage: storage });
    saveShortcuts(true);
    expect(loadShortcuts()).toBe(true);
    saveShortcuts(false);
    expect(loadShortcuts()).toBe(false);
  });

  it("stays off when storage holds anything but the saved on value", () => {
    vi.stubGlobal("window", { localStorage: fakeStorage({ "trustmerge.shortcuts": "maybe" }) });
    expect(loadShortcuts()).toBe(false);
  });

  it("works without storage: off, and saving does not throw", () => {
    const blocked = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
    };
    vi.stubGlobal("window", { localStorage: blocked });
    expect(loadShortcuts()).toBe(false);
    expect(() => saveShortcuts(true)).not.toThrow();
  });
});
