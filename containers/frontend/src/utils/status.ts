// One place that maps API status and action codes to the words and visual
// treatment the interface uses for them.
import type { DecisionOut, Status } from "../api/client";

/**
 * tone picks the visual treatment, the same everywhere in the app:
 * auto = plain ink, review = highlighter, unresolved = hatched, reviewer = blue pen.
 */
export type Tone = "auto" | "review" | "unresolved" | "reviewer";

export const STATUS_INFO: Record<Status, { label: string; tone: Tone; mark: string }> = {
  auto_accepted: { label: "Auto-accepted", tone: "auto", mark: "" },
  needs_review: { label: "Needs review", tone: "review", mark: "" },
  unresolved: { label: "Unresolved", tone: "unresolved", mark: "" },
  reviewer_accepted: { label: "Accepted by reviewer", tone: "reviewer", mark: "✓" },
  reviewer_edited: { label: "Edited by reviewer", tone: "reviewer", mark: "✎" },
  reviewer_unresolved: { label: "Marked unresolved by reviewer", tone: "reviewer", mark: "✕" },
};

export const STATUS_ORDER = Object.keys(STATUS_INFO) as Status[];

const ACTION_LABELS: Record<DecisionOut["action"], string> = {
  accept: "Accepted",
  edit: "Edited",
  unresolved: "Marked unresolved",
};

export function actionLabel(action: DecisionOut["action"]): string {
  return ACTION_LABELS[action];
}
