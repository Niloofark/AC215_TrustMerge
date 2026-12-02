// The job routes of the TrustMerge API: start a job, follow it, retry it, and ask what the server can do.
import { buildQuery, request } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type Job = Schemas["JobStatus"];
export type JobPage = Schemas["JobPage"];
export type Capabilities = Schemas["Capabilities"];
export type MethodAvailability = Schemas["MethodAvailability"];
export type SingleJobRequest = Schemas["SingleJobRequest"];
export type SingleEntry = Schemas["SingleEntry"];
export type JobState = Job["state"];
export type JobStage = Job["stage"];
export type MatchingMethod = Job["matching_method"];
export type FusionMethod = Job["fusion_method"];
export type JobErrorCode = NonNullable<Job["error"]>["code"];

/** The columns of the target schema a source column can map to (`id` is the company ID). */
export const TARGET_COLUMNS = ["id", "name", "founded", "country", "city", "industry", "assets", "revenue", "keypeople"] as const;
export type TargetColumn = (typeof TARGET_COLUMNS)[number];

/** The `spec` part of POST /api/jobs/batch (the API's JobSpec; it is JSON text, so it has no generated type). */
export type JobSpec = {
  source_name: string;
  mappings: { source_column: string; target_column: TargetColumn }[];
  matching_method: MatchingMethod;
  fusion_method: FusionMethod;
};

export type JobQuery = { limit?: number; offset?: number; state?: JobState };

const jobPath = (jobId: string) => `/api/jobs/${encodeURIComponent(jobId)}`;
const keyHeader = (key: string) => ({ "Idempotency-Key": key });

export const jobsApi = {
  capabilities: () => request<Capabilities>("/api/capabilities"),

  list: (query: JobQuery = {}) => request<JobPage>(`/api/jobs${buildQuery(query)}`),

  get: (jobId: string) => request<Job>(jobPath(jobId)),

  /** The same `key` for the same request makes the API return the first job instead of starting another. */
  createBatch: (file: File, spec: JobSpec, key: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("spec", JSON.stringify(spec));
    return request<Job>("/api/jobs/batch", { method: "POST", body: form, headers: keyHeader(key) });
  },

  createSingle: (body: SingleJobRequest, key: string) =>
    request<Job>("/api/jobs/single", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...keyHeader(key) },
      body: JSON.stringify(body),
    }),

  createJevDemo: (key: string) =>
    request<Job>("/api/jobs/demo/jev", { method: "POST", headers: keyHeader(key) }),

  retry: (jobId: string, key: string) =>
    request<Job>(`${jobPath(jobId)}/retry`, { method: "POST", headers: keyHeader(key) }),
};
