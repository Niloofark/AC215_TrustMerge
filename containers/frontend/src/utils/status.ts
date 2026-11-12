// One place that maps API status and action codes to the words and visual
// treatment the interface uses for them.
import type { DecisionOut, Status } from "../api/client";

/**
 * tone picks the visual treatment, the same everywhere in the app:
 * auto = plain ink, review = amber dashed, unresolved = italic, reviewer = indigo.
 */
export type Tone = "auto" | "review" | "unresolved" | "reviewer";

export const STATUS_INFO: Record<Status, { label: string; tone: Tone; mark: string }> = {
  auto_accepted: { label: "Auto-accepted", tone: "auto", mark: "" },
  needs_review: { label: "Needs review", tone: "review", mark: "" },
  // The API's `unresolved` status means no source gives a value; a reviewer's own "unresolved" decision keeps its name.
  unresolved: { label: "No source value", tone: "unresolved", mark: "" },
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

const FUSION_DECISION_LABELS: Record<DecisionOut["fusion_decision"], string> = {
  accept: "auto-accepted",
  review: "needed review",
  unresolved: "had no source value",
};

/** The run's own label for a value when a reviewer acted on it. */
export function fusionDecisionLabel(decision: DecisionOut["fusion_decision"]): string {
  return FUSION_DECISION_LABELS[decision];
}
