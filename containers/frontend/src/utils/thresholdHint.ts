import { formatThreshold } from "./format";
import type { RunSummary } from "../api/client";

/** Said under the slider for every run: what the slider does and does not change. */
export const WHAT_IF_HINT =
  "Moving the slider is a what-if: the counts, queue and export use it; the saved run does not change.";

/**
 * Where the run's default threshold comes from. The API sends the value but not whether run.json set it; fusion
 * writes one for every run that has model scores, and a run without them takes the API's default.
 * A threshold of 1 is what fusion writes when no threshold met the run's error tolerance (it accepts nothing).
 */
export function thresholdHint(run: Pick<RunSummary, "confidence_source" | "default_threshold">): string {
  const value = formatThreshold(run.default_threshold);
  if (run.default_threshold >= 1) {
    return `Run default ${value}: fusion found no threshold that met the run's error tolerance, so the run accepts nothing automatically.`;
  }
  if (run.confidence_source === "model") {
    return `Run default ${value}: chosen on validation data so that we are 95% sure at most 5% of auto-accepted values are wrong.`;
  }
  return `Default ${value}: the API's default for runs without a calibrated model.`;
}
