import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useApi, useDebouncedValue } from "./hooks";

// These tests have no DOM (the project has no jsdom or Testing Library), so a hook cannot be rendered. This stand-in
// for React runs a hook function the way React does for the two hooks used here: state that survives a re-render, and
// effects that run after a render when their dependencies changed, cleaning up the previous run first. The mock below
// replaces "react" for hooks.ts only; the hooks under test are the real ones.
const runtime = vi.hoisted(() => {
  type Effect = { deps?: readonly unknown[]; cleanup?: unknown };
  const state = {
    values: [] as unknown[],
    effects: [] as Effect[],
    pending: [] as Array<() => void>,
    stateCursor: 0,
    effectCursor: 0,
    // State set while effects run is applied after they all have, as React batches it.
    flushing: false,
    dirty: false,
    render: () => {},
  };

  function useState<T>(initial: T | (() => T)) {
    const index = state.stateCursor++;
    if (!(index in state.values)) state.values[index] = typeof initial === "function" ? (initial as () => T)() : initial;
    const set = (next: T | ((previous: T) => T)) => {
      const value = typeof next === "function" ? (next as (previous: T) => T)(state.values[index] as T) : next;
      if (Object.is(value, state.values[index])) return;
      state.values[index] = value;
      if (state.flushing) state.dirty = true;
      else state.render();
    };
    return [state.values[index] as T, set] as const;
  }

  function useEffect(effect: () => unknown, deps?: readonly unknown[]) {
    const index = state.effectCursor++;
    const previous = state.effects[index];
    if (previous?.deps && deps && deps.length === previous.deps.length && deps.every((d, i) => Object.is(d, previous.deps?.[i]))) {
      return;
    }
    state.pending.push(() => {
      if (typeof previous?.cleanup === "function") previous.cleanup();
      state.effects[index] = { deps };
      state.effects[index].cleanup = effect();
    });
  }

  return { state, useState, useEffect };
});

vi.mock("react", () => ({ useState: runtime.useState, useEffect: runtime.useEffect }));

/** Renders `hook(props)`, re-renders on `rerender(props)` and when a hook sets state; `result.current` is the latest return value. */
function renderHook<P, R>(hook: (props: P) => R, initial: NoInfer<P>) {
  const { state } = runtime;
  state.values = [];
  state.effects = [];
  state.pending = [];
  state.flushing = false;
  const result = {} as { current: R };
  let props = initial;
  const render = () => {
    do {
      state.dirty = false;
      state.stateCursor = 0;
      state.effectCursor = 0;
      result.current = hook(props);
      const effects = state.pending;
      state.pending = [];
      state.flushing = true;
      for (const run of effects) run();
      state.flushing = false;
    } while (state.dirty);
  };
  state.render = render;
  render();
  return {
    result,
    rerender(next: P) {
      props = next;
      render();
    },
    unmount() {
      for (const effect of state.effects) if (typeof effect.cleanup === "function") effect.cleanup();
    },
  };
}

/** A promise that the test settles by hand, to control which of two requests answers first. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

beforeEach(() => {
  vi.useFakeTimers();
  // hooks.ts calls window.setTimeout; under Node, window is the global object, whose timers the fake clock replaces.
  vi.stubGlobal("window", globalThis);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useDebouncedValue", () => {
  it("keeps the old value while the input keeps changing, then settles on the last one", () => {
    const hook = renderHook((value: number) => useDebouncedValue(value, 200), 0.5);
    // A slider drag from 0.50 to 1.00: one step every 4 ms.
    for (let step = 51; step <= 100; step++) {
      hook.rerender(step / 100);
      if (step < 100) vi.advanceTimersByTime(4);
    }
    expect(hook.result.current).toBe(0.5);
    vi.advanceTimersByTime(199);
    expect(hook.result.current).toBe(0.5);
    vi.advanceTimersByTime(1);
    expect(hook.result.current).toBe(1);
    hook.unmount();
  });
});

describe("a debounced value that drives a request, as the review page's slider does", () => {
  it("requests only the starting value and the settled one, not the steps in between", () => {
    const load = vi.fn((threshold: number) => Promise.resolve(threshold));
    const hook = renderHook((threshold: number) => {
      const settled = useDebouncedValue(threshold, 200);
      return useApi(() => load(settled), [settled]);
    }, 0.5);
    expect(load.mock.calls).toEqual([[0.5]]);
    for (let step = 51; step <= 100; step++) {
      hook.rerender(step / 100);
      if (step < 100) vi.advanceTimersByTime(4);
    }
    expect(load.mock.calls).toEqual([[0.5]]);
    vi.advanceTimersByTime(200);
    expect(load.mock.calls).toEqual([[0.5], [1]]);
    hook.unmount();
  });
});

describe("useApi", () => {
  it("ignores a slow answer to an older request when a newer one has already answered", async () => {
    const slow = deferred<string>();
    const fast = deferred<string>();
    const answers: Record<string, Promise<string>> = { "0.8": slow.promise, "0.9": fast.promise };
    const hook = renderHook((threshold: string) => useApi(() => answers[threshold], [threshold]), "0.8");
    hook.rerender("0.9");
    fast.resolve("answer for 0.9");
    await vi.advanceTimersByTimeAsync(0);
    expect(hook.result.current.data).toBe("answer for 0.9");
    slow.resolve("answer for 0.8");
    await vi.advanceTimersByTimeAsync(0);
    expect(hook.result.current.data).toBe("answer for 0.9");
    expect(hook.result.current.loading).toBe(false);
    hook.unmount();
  });
});
