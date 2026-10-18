import type { Cell, DecisionIn, Option } from "../api/client";

export type Decision = { action: DecisionIn["action"]; value: string | null; note: string };

type MatchEvidence = Pick<Cell, "attribute"> & {
  options: ReadonlyArray<Pick<Option, "value" | "sources">>;
};

/** Multiple source-backed company names can indicate an incorrect entity match. */
export function nameConflict(cell: MatchEvidence): { possibleWrongMatch: boolean; nameCount: number } {
  const names = cell.attribute === "name"
    ? new Set(cell.options.filter((option) => option.sources.length > 0)
      .map((option) => option.value.trim()).filter(Boolean))
    : new Set<string>();
  return { possibleWrongMatch: names.size > 1, nameCount: names.size };
}

/** None supported is an unresolved decision; a blank candidate cannot be accepted. */
export function acceptanceDecision(chosen: string | null, note: string): Decision | null {
  if (chosen === null) return { action: "unresolved", value: null, note };
  if (!chosen.trim()) return null;
  return { action: "accept", value: chosen, note };
}
