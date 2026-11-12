import { formatThreshold } from "./format";
import type { RunSummary } from "../api/client";

/** Said under the slider for every run: what the slider does and does not change. */
export const WHAT_IF_HINT =
  "Moving the slider is a what-if: the counts, queue and export use it; the saved run does not change.";

/**
 * Where the run's default threshold comes from. The API sends the value but not whether run.json set it, nor the
 * run's error tolerance (1%, 2% or 5%), so the text states only what holds for every run. Fusion picks a threshold
 * on its validation companies for the tolerance; that is a validation result, not a guarantee for new values.
 * A threshold of 1 accepts nothing: a run whose fusion found no threshold within its error tolerance is saved with
 * threshold null, which the API turns into 1.
 */
export function thresholdHint(run: Pick<RunSummary, "default_threshold">): string {
  const value = formatThreshold(run.default_threshold);
  if (run.default_threshold >= 1) {
    return `Default ${value}: nothing is accepted automatically (a run whose fusion found no threshold within its error tolerance defaults to 1).`;
  }
  return `Default ${value}: fusion picks a run's threshold on its validation companies, for the run's error tolerance; a run saved without one uses the API's default. A validation result, not a guarantee.`;
}
