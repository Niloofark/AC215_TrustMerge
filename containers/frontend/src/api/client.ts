// Small typed client for the TrustMerge API. Types come from schema.d.ts,
// which `npm run gen:api` generates from openapi.json.
import type { components, paths } from "./schema";

type Schemas = components["schemas"];
export type RunInfo = Schemas["RunInfo"];
export type RunSummary = Schemas["RunSummary"];
export type SchemaAttribute = Schemas["SchemaAttribute"];
export type SourcePreview = Schemas["SourcePreview"];
export type SourceCount = Schemas["SourceCount"];
export type Cell = Schemas["CellOut"];
export type CellDetail = Schemas["CellDetail"];
export type CellPage = Schemas["CellPage"];
export type Option = Schemas["OptionOut"];
export type RecordPage = Schemas["RecordPage"];
export type RecordOut = Schemas["RecordOut"];
export type DecisionIn = Schemas["DecisionIn"];
export type DecisionOut = Schemas["DecisionOut"];
export type Status = Schemas["RecordCell"]["status"];

export type CellQuery = NonNullable<
  paths["/api/runs/{run_id}/cells"]["get"]["parameters"]["query"]
>;
export type RecordQuery = NonNullable<
  paths["/api/runs/{run_id}/records"]["get"]["parameters"]["query"]
>;

type QueryValue = string | number | boolean | null | undefined;

/** Turns {a: 1, b: undefined} into "?a=1". Empty, null and undefined values are left out. */
export function buildQuery(params: Record<string, QueryValue> = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export class ApiError extends Error {
  status: number;
  /** The `detail.code` of a job route's error (`job_not_found`, `method_unavailable`, ...), when it has one. */
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.name = "ApiError";
  }
}

/** FastAPI errors carry `detail` as a string or as a list of validation errors; job routes send `{code, message}`. */
export function errorMessage(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown })?.msg)
      .filter((msg): msg is string => typeof msg === "string");
    if (messages.length) return messages.join("; ");
  }
  const object = detail as { message?: unknown; errors?: unknown } | null | undefined;
  if (typeof object?.message === "string" && object.message) {
    const fields = Array.isArray(object.errors)
      ? object.errors.flatMap((item: { loc?: unknown[]; msg?: unknown }) =>
          typeof item?.msg === "string" ? [`${String(item.loc?.at(-1) ?? "")}: ${item.msg}`] : [],
        )
      : [];
    return fields.length ? `${object.message} ${fields.join("; ")}` : object.message;
  }
  return `Request failed with status ${status}`;
}

/** The `detail.code` of a job route's error body, if there is one. */
export function errorCode(body: unknown): string | undefined {
  const code = ((body as { detail?: unknown } | null)?.detail as { code?: unknown } | null | undefined)?.code;
  return typeof code === "string" ? code : undefined;
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, errorMessage(response.status, body), errorCode(body));
  return body as T;
}

const runPath = (runId: string) => `/api/runs/${encodeURIComponent(runId)}`;

export const api = {
  runs: () => request<RunInfo[]>("/api/runs"),

  schema: () => request<SchemaAttribute[]>("/api/schema"),

  summary: (runId: string, threshold?: number) =>
    request<RunSummary>(runPath(runId) + buildQuery({ threshold })),

  cells: (runId: string, query: CellQuery) =>
    request<CellPage>(`${runPath(runId)}/cells${buildQuery(query)}`),

  cell: (runId: string, cellId: string, threshold?: number) =>
    request<CellDetail>(
      `${runPath(runId)}/cells/${encodeURIComponent(cellId)}${buildQuery({ threshold })}`,
    ),

  records: (runId: string, query: RecordQuery) =>
    request<RecordPage>(`${runPath(runId)}/records${buildQuery(query)}`),

  decide: (runId: string, decision: DecisionIn) =>
    request<DecisionOut>(`${runPath(runId)}/decisions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(decision),
    }),

  previewSource: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<SourcePreview>("/api/sources/preview", { method: "POST", body: form });
  },
};

/** Download links are plain URLs so the browser handles the file. */
export const exportCsvUrl = (runId: string, threshold?: number) =>
  `${runPath(runId)}/export.csv${buildQuery({ threshold })}`;

export const decisionLogUrl = (runId: string) => `${runPath(runId)}/decisions.jsonl`;

/** Benchmark accuracy for one split, read from the untyped `scores` field of a run summary. */
export type SplitScore = { split: string; overall: number; perAttribute: Record<string, number> };

export function readScores(scores: RunSummary["scores"]): SplitScore[] {
  if (!scores) return [];
  return ["validation", "test"].flatMap((split) => {
    const entry = scores[split];
    if (typeof entry?.overall_accuracy_all_gold !== "number") return [];
    const perAttribute = entry.per_attribute_accuracy_all_gold ?? {};
    return [{ split, overall: entry.overall_accuracy_all_gold, perAttribute }];
  });
}
