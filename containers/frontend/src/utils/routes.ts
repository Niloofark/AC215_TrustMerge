// The selected run and threshold live in the URL, so every screen, link and
// browser refresh agrees on them without a global store.
import { useSearchParams } from "react-router-dom";
import { buildQuery } from "../api/client";

export const THRESHOLD_MIN = 0.5;
// Up to 1 in steps of 0.01: a run's own threshold can be high (a calibrated model's 0.957), and 1 is the default of a
// run whose own decisions accept nothing.
export const THRESHOLD_MAX = 1;
export const THRESHOLD_STEP = 0.01;
// How long the slider must rest before the page asks the API for the new threshold. A drag crosses up to 50 steps in a
// second, and each step would send two requests (the summary and the queue).
export const THRESHOLD_DEBOUNCE_MS = 200;

/** Reads ?threshold=0.8. Anything outside the slider's range means "use the run default". */
export function parseThreshold(text: string | null): number | undefined {
  if (text === null || text.trim() === "") return undefined;
  const value = Number(text);
  return Number.isFinite(value) && value >= THRESHOLD_MIN && value <= THRESHOLD_MAX ? value : undefined;
}

export function sourcesPath(runId?: string, threshold?: number): string {
  return "/" + buildQuery({ run: runId, threshold });
}

export function runPagePath(runId: string, page: "review" | "export", threshold?: number): string {
  return `/runs/${encodeURIComponent(runId)}/${page}${buildQuery({ threshold })}`;
}

/** Select a run. A threshold chosen for another run is dropped: each run has its own default. */
export function withRun(current: URLSearchParams, runId: string): URLSearchParams {
  const next = new URLSearchParams(current);
  const previous = current.get("run");
  if (previous !== null && previous !== runId) next.delete("threshold");
  next.set("run", runId);
  return next;
}

/** The threshold chosen in the URL (undefined: the run's default), a setter, and a reset to the run's default. */
export function useThreshold(): [number | undefined, (value: number) => void, () => void] {
  const [params, setParams] = useSearchParams();
  const threshold = parseThreshold(params.get("threshold"));
  const update = (value: number | undefined) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value === undefined) next.delete("threshold");
        else next.set("threshold", value.toFixed(2));
        return next;
      },
      { replace: true },
    );
  return [threshold, (value: number) => update(value), () => update(undefined)];
}
