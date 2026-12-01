import type { ExtractResponse } from "../api/extract";
import { emptyEntry, type EntryFields } from "./jobs";

export type ExtractEvidence = Partial<Record<keyof EntryFields, { value: string; quote: string; number?: string | null }>>;

/** Ingestion accepts digits, optional decimal point, and display commas only. */
export function isPlainNumber(value: string): boolean {
  return /^[0-9]+(?:\.[0-9]+)?$/.test(value.replaceAll(",", ""));
}

/** Turn the server's supported suggestions into the existing one-company form fields. */
export function entryFromExtract(response: ExtractResponse): EntryFields {
  const entry = emptyEntry();
  entry.id = response.suggested_id;
  for (const value of response.fields) {
    const money = value.field === "assets" || value.field === "revenue";
    entry[value.field] = money ? (value.number ?? "") : value.value;
  }
  return entry;
}

/** Keep the original proposed value beside its quote, so edits do not overwrite the evidence. */
export function evidenceFor(response: ExtractResponse): ExtractEvidence {
  return Object.fromEntries(response.fields.map((value) => [value.field, { value: value.value, quote: value.quote, number: value.number }])) as ExtractEvidence;
}
