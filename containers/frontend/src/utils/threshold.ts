// Words for the auto-accept threshold. Runs written by the fusion engine come with
// the threshold it chose for an error tolerance; that threshold is null when no
// threshold meets the tolerance, and then nothing is auto-accepted.
import type { RunInfo } from "../api/client";
import { formatConfidence } from "./format";

type RunThreshold = Pick<RunInfo, "threshold" | "engine_tolerance">;

/** 0.75 -> "0.75"; null -> "none". */
export function formatThreshold(value: number | null): string {
  return value === null ? "none" : value.toFixed(2);
}

/** 0.01 -> "1%", 0.025 -> "2.5%". */
function formatTolerance(value: number): string {
  return `${Number((value * 100).toFixed(1))}%`;
}

/** Where the applied threshold comes from, when it is the fusion engine's and not one the reviewer chose. */
export function thresholdNote(run: RunThreshold, chosen: number | undefined): string | undefined {
  if (chosen !== undefined || run.engine_tolerance === null) return undefined;
  const tolerance = formatTolerance(run.engine_tolerance);
  return run.threshold === null
    ? `No threshold meets ${tolerance} error, so nothing is auto-accepted.`
    : `Fusion engine's threshold for ${tolerance} error.`;
}

/** Why a value is waiting for review. */
export function reviewReason(confidence: number | null, threshold: number | null): string {
  if (threshold === null) return "No threshold meets the error tolerance, so every value is reviewed.";
  if (confidence === null) {
    return `Confidence ${formatConfidence(confidence)} is below the auto-accept threshold ${formatThreshold(threshold)}.`;
  }
  // Two decimals can make a confidence just below the threshold (0.99996 < 1) look equal to it.
  let digits = 2;
  while (digits < 6 && confidence.toFixed(digits) === threshold.toFixed(digits)) digits += 1;
  return `Confidence ${confidence.toFixed(digits)} is below the auto-accept threshold ${threshold.toFixed(digits)}.`;
}
