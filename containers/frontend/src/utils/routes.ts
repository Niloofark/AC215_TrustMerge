// The selected run and threshold live in the URL, so every screen, link and
// browser refresh agrees on them without a global store.
import { useSearchParams } from "react-router-dom";
import { buildQuery } from "../api/client";

export const THRESHOLD_MIN = 0.5;
// Up to 0.99 in steps of 0.01, so a run's own threshold (e.g. a calibrated model's 0.96) fits the slider.
export const THRESHOLD_MAX = 0.99;
export const THRESHOLD_STEP = 0.01;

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

export function useThreshold(): [number | undefined, (value: number) => void] {
  const [params, setParams] = useSearchParams();
  const threshold = parseThreshold(params.get("threshold"));
  const setThreshold = (value: number) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set("threshold", value.toFixed(2));
        return next;
      },
      { replace: true },
    );
  return [threshold, setThreshold];
}
