import { useEffect, useState, type DependencyList } from "react";
import { api } from "../api/client";

type ApiState<T> = { data?: T; error?: string; loading: boolean };

/**
 * Runs `load` whenever `deps` change and tracks its result.
 * The previous data stays visible while a new request is in flight,
 * and a response that arrives after the inputs changed is ignored.
 */
export function useApi<T>(load: () => Promise<T>, deps: DependencyList) {
  const [state, setState] = useState<ApiState<T>>({ loading: true });
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let current = true;
    setState((previous) => ({ ...previous, loading: true }));
    load().then(
      (data) => current && setState({ data, loading: false }),
      (error: unknown) =>
        // Keep the last good data on screen; a transient failure should not empty the page.
        current &&
        setState((previous) => ({
          ...previous,
          error: error instanceof Error ? error.message : String(error),
          loading: false,
        })),
    );
    return () => {
      current = false;
    };
    // `load` is a new function on every render, so the caller lists what it depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- deps come from the caller, as documented above
  }, [...deps, version]);

  return { ...state, reload: () => setVersion((v) => v + 1) };
}

/** Returns `value` once it has stopped changing for `delay` ms (used for search boxes). */
export function useDebouncedValue<T>(value: T, delay = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/** Maps attribute keys such as "keypeople" to schema titles such as "Key People". */
export function useAttributeTitles(): (name: string) => string {
  const schema = useApi(api.schema, []);
  return (name) => schema.data?.find((attribute) => attribute.name === name)?.title ?? name;
}

/**
 * Calls handlers[event.key] for single-key shortcuts, except while the user is
 * typing in a text field. Held-down keys do not repeat, so holding "a" cannot accept a
 * run of cells. Re-subscribes on every render so handlers see fresh state.
 */
export function useShortcuts(handlers: Record<string, () => void>, enabled = true) {
  useEffect(() => {
    if (!enabled) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement;
      if (target.closest("textarea, select, [contenteditable]")) return;
      if (target.matches("input:not([type=radio]):not([type=checkbox]):not([type=range])")) return;
      const handler = handlers[event.key];
      if (handler) {
        event.preventDefault();
        handler();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });
}
