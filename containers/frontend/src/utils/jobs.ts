// Helpers for the job screens: paths, the stage stepper, plain error messages, the column mapping form, and polling.
import { useEffect, useState } from "react";
import { ApiError, type SourcePreview } from "../api/client";
import {
  jobsApi,
  type Capabilities,
  type FusionMethod,
  type Job,
  type JobErrorCode,
  type JobSpec,
  type JobStage,
  type MatchingMethod,
  type MethodAvailability,
  type SingleEntry,
  type SingleJobRequest,
  type TargetColumn,
} from "../api/jobs";

export const jobPath = (jobId: string) => `/jobs/${encodeURIComponent(jobId)}`;
export const newJobPath = (kind: "file" | "company" | "text" | "demo" = "file") =>
  kind === "file" ? "/jobs/new" : `/jobs/new?kind=${kind}`;

type PendingFile = { file: File; preview: SourcePreview };
let pendingFile: PendingFile | undefined;

export function rememberPendingFile(file: File, preview: SourcePreview): void {
  pendingFile = { file, preview };
}

export function takePendingFile(): PendingFile | undefined {
  const value = pendingFile;
  pendingFile = undefined;
  return value;
}

/** A job is final when it has succeeded or failed: nothing more will change. */
export const isFinal = (job: Pick<Job, "state">) => job.state === "succeeded" || job.state === "failed";

export const shortId = (jobId: string) => jobId.slice(0, 8);

// ---------- stages ----------

export const STAGE_ORDER: JobStage[] = ["queued", "preparing", "matching", "merging", "fusing", "publishing", "done"];
export const STAGE_LABEL: Record<JobStage, string> = {
  queued: "Queued",
  preparing: "Preparing the data",
  matching: "Matching",
  merging: "Merging the matches",
  fusing: "Fusing the records",
  publishing: "Publishing the run",
  done: "Done",
};
export type StepStatus = "done" | "current" | "pending" | "failed";

/** The stepper: every stage with whether it is done, running, failed or still to come. */
export function stageSteps(job: Pick<Job, "state" | "stage">): { stage: JobStage; label: string; status: StepStatus }[] {
  const at = STAGE_ORDER.indexOf(job.stage);
  return STAGE_ORDER.map((stage, index) => {
    let status: StepStatus;
    if (job.state === "succeeded" || index < at) status = "done";
    else if (index === at) status = job.state === "failed" ? "failed" : "current";
    else status = "pending";
    return { stage, label: STAGE_LABEL[stage], status };
  });
}

/** "2 of 5 chunks matched", once matching has started; undefined before the file is split. */
export function chunkText(job: Pick<Job, "stage" | "chunks">): string | undefined {
  const { total, succeeded, running, failed, skipped } = job.chunks;
  if (total === 0 || STAGE_ORDER.indexOf(job.stage) < STAGE_ORDER.indexOf("matching")) return undefined;
  const parts = [`${succeeded} of ${total} ${total === 1 ? "chunk" : "chunks"} matched`];
  if (running) parts.push(`${running} running`);
  if (failed) parts.push(`${failed} failed`);
  if (skipped) parts.push(`${skipped} skipped`);
  return parts.join(", ");
}

/** "45 s", "2 min 14 s", "1 h 5 min". */
export function formatDuration(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return seconds % 60 ? `${minutes} min ${seconds % 60} s` : `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

/** Time since the job was made, up to its end (or `now` while it is not final). */
export function elapsedMs(job: Pick<Job, "created_at" | "finished_at">, now: number): number {
  const end = job.finished_at ? Date.parse(job.finished_at) : now;
  return Math.max(0, end - Date.parse(job.created_at));
}

// ---------- messages ----------

/** A plain message per worker error code. The job page falls back to the worker's own message for a new code. */
export const JOB_ERROR_TEXT: Record<JobErrorCode, string> = {
  not_implemented: "The worker does not run this step yet.",
  mapping_incomplete: "The column mapping was incomplete, so the pipeline did not start. Check the ID column and at least one attribute.",
  ingestion_failed: "Reading and cleaning the file failed.",
  matching_failed: "Matching failed. This usually means the worker ran out of memory: jobs need Docker memory of 12 GB or more.",
  merge_failed: "Combining the matches from all chunks failed.",
  fusion_failed: "Fusing the matched records into one record per company failed.",
  publish_failed: "The finished run could not be saved.",
  publish_conflict: "A run with this name already exists, so nothing was saved.",
  stage_timeout: "A step took longer than its time limit and was stopped.",
  worker_lost: "The worker stopped while it ran this job, for example because the computer went to sleep.",
  jev_unavailable: "Jev was not available when the job needed it.",
  jev_budget_exceeded: "This job exceeded its Jev budget. Start a new job with fewer companies, or choose Splink matching and tuned rules.",
  jev_error: "Jev returned an error.",
};

export function jobErrorText(error: Job["error"]): string {
  if (!error) return "The job failed.";
  return JOB_ERROR_TEXT[error.code] ?? error.message ?? "The job failed.";
}

/** What to show for a failed request: the API's own message for its error codes, else the error's text. */
export function submitErrorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : String(error);
}

/** One line on why jobs can't start from the app, from /api/capabilities. */
export function unavailableReason(caps: Capabilities): string {
  if (caps.matching.splink.reason) return caps.matching.splink.reason;
  if (!caps.jobs_enabled) return "Background jobs are turned off on this server.";
  if (!caps.queue_reachable) return "The job queue is not reachable.";
  if (caps.workers === 0) return "No worker is running.";
  return "Jobs are not available.";
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

// ---------- the mapping form ----------

export const ATTRIBUTE_LABEL: Record<Exclude<TargetColumn, "id">, string> = {
  name: "Name",
  founded: "Founded",
  country: "Country",
  city: "City",
  industry: "Industry",
  assets: "Assets",
  revenue: "Revenue",
  keypeople: "Key people",
};
export const ATTRIBUTES = Object.keys(ATTRIBUTE_LABEL) as Exclude<TargetColumn, "id">[];

const SOURCE_NAME = /^[a-z0-9]+(?:_[a-z0-9]+)*$/;
export const SOURCE_NAME_HELP = "Use lowercase letters, digits and single underscores, up to 40 characters.";
export const isValidSourceName = (name: string) => name.length <= 40 && SOURCE_NAME.test(name);

/** "Acme List 2026.csv" -> "acme_list_2026". */
export function defaultSourceName(filename: string): string {
  const base = filename
    .replace(/\.[^.]*$/, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40)
    .replace(/_+$/, "");
  return base || "my_source";
}

type PreviewColumn = Pick<SourcePreview["columns"][number], "name" | "suggested_attribute">;

/** The column that most likely holds the company ID: the preview's own suggestion, else a name such as `id` or `Company ID`. */
export function guessIdColumn(columns: PreviewColumn[]): string {
  const suggested = columns.find((column) => column.suggested_attribute === "id");
  if (suggested) return suggested.name;
  const looksLikeId = (name: string) => /^(id|uid|key)$/i.test(name.trim()) || /(^|[\s_.-])id$/i.test(name.trim());
  return columns.find((column) => looksLikeId(column.name))?.name ?? "";
}

/** Each column's target from the preview's suggestions, leaving the ID column out (it has its own select). */
export function initialTargets(columns: PreviewColumn[], idColumn: string): Record<string, TargetColumn | ""> {
  const targets: Record<string, TargetColumn | ""> = {};
  for (const column of columns) {
    const suggestion = column.suggested_attribute;
    const known = suggestion && (ATTRIBUTES as string[]).includes(suggestion) ? (suggestion as TargetColumn) : "";
    targets[column.name] = column.name === idColumn ? "" : known;
  }
  return targets;
}

export type Methods = { matching: MatchingMethod; fusion: FusionMethod };
export const DEFAULT_METHODS: Methods = { matching: "splink", fusion: "tuned" };
export const usesJev = (methods: Methods) => methods.matching === "jev" || methods.fusion === "jev";

// Keep the public ceiling and split in sync with tm_worker/cloud.py and tm_worker/stages.py.
export const PUBLIC_JEV_MAX_USD = 0.25;
const PUBLIC_JEV_MATCH_USD = PUBLIC_JEV_MAX_USD * 0.4;
const PUBLIC_JEV_FUSION_USD = PUBLIC_JEV_MAX_USD - PUBLIC_JEV_MATCH_USD;

/** Estimate input cost before matching finds the actual candidates. The sample sizes are in docs/jev.md. */
export function publicCsvJevEstimate(caps: Capabilities, rows: number, bytes: number) {
  if (!caps.browser_jobs || rows > caps.jev_max_rows || !caps.matching.jev.available || !caps.fusion.jev.available) return;
  const usdPerByte = 0.042 / (4 * 1_000_000);
  const matching = (3_000 * rows + bytes) * usdPerByte;
  const fusion = (2_000 * rows + 2 * bytes) * usdPerByte;
  return { matching, fusion, overBudget: matching > PUBLIC_JEV_MATCH_USD || fusion > PUBLIC_JEV_FUSION_USD };
}

export function initialMethods(caps: Capabilities, rows: number, overBudget = false): Methods {
  if (!caps.browser_jobs || rows > caps.jev_max_rows || overBudget) return DEFAULT_METHODS;
  return {
    matching: caps.matching.jev.available ? "jev" : "splink",
    fusion: caps.fusion.jev.available ? "jev" : "tuned",
  };
}

/** The calibrated model was trained on Splink scores, so Jev matching can't use it: fusion falls back to tuned. */
export function normalizeMethods(methods: Methods): Methods {
  return methods.matching === "jev" && methods.fusion === "calibrated" ? { ...methods, fusion: "tuned" } : methods;
}

export const CALIBRATED_AFTER_JEV = "The calibrated model was trained on Splink scores, so it can't follow Jev matching.";

/** Whether the worker offers a method now, with the reason it doesn't. */
export function methodAvailability(
  caps: Capabilities | undefined,
  kind: "matching" | "fusion",
  method: MatchingMethod | FusionMethod,
): MethodAvailability {
  if (!caps) return { available: false, reason: "Checking what the server can do…" };
  const group = (kind === "matching" ? caps.matching : caps.fusion) as Record<string, MethodAvailability>;
  return group[method] ?? { available: false, reason: "This method is not known to the server." };
}

export type JobForm = {
  idColumn: string;
  targets: Record<string, string>;
  sourceName: string;
  nRows: number;
  methods: Methods;
};

/** Why the job can't be submitted yet, in one sentence; undefined when it can. */
export function submitProblem(form: JobForm, caps?: Capabilities): string | undefined {
  if (!form.idColumn) return "Choose the column that holds each company's ID.";
  const used = Object.entries(form.targets).filter(([column, target]) => target && column !== form.idColumn);
  if (used.length === 0) return "Map at least one other column to a company attribute, such as Name.";
  const seen = new Set<string>();
  for (const [, target] of used) {
    if (seen.has(target)) return `Two columns are mapped to ${ATTRIBUTE_LABEL[target as keyof typeof ATTRIBUTE_LABEL] ?? target}. Each attribute takes one column.`;
    seen.add(target);
  }
  if (!isValidSourceName(form.sourceName)) return `The source name is not valid. ${SOURCE_NAME_HELP}`;
  return methodsProblem(form.methods, form.nRows, caps);
}

/** Whether the file is within the limits in /api/capabilities; the API checks again. */
export function fileProblem(
  file: Pick<File, "size">,
  preview: Pick<SourcePreview, "n_rows" | "n_columns">,
  caps?: Capabilities,
): string | undefined {
  if (!caps) return undefined;
  if (file.size > caps.max_upload_bytes) return `The file is larger than ${Math.floor(caps.max_upload_bytes / 1_048_576)} MB.`;
  if (preview.n_rows > caps.max_rows) return `The file has ${preview.n_rows.toLocaleString("en-US")} rows; a job takes at most ${caps.max_rows.toLocaleString("en-US")}.`;
  if (preview.n_columns > caps.max_columns) return `The file has ${preview.n_columns} columns; a job takes at most ${caps.max_columns}.`;
  return undefined;
}

/** Why the chosen methods can't run for a file of `nRows` rows; undefined when they can. */
export function methodsProblem(methods: Methods, nRows: number, caps?: Capabilities): string | undefined {
  if (methods.matching === "jev" && methods.fusion === "calibrated") return CALIBRATED_AFTER_JEV;
  for (const [kind, method] of [["matching", methods.matching], ["fusion", methods.fusion]] as const) {
    const state = methodAvailability(caps, kind, method);
    if (!state.available) return state.reason ?? "A chosen method is not available.";
  }
  if (usesJev(methods) && caps && nRows > caps.jev_max_rows) {
    return `A job that uses Jev takes at most ${caps.jev_max_rows.toLocaleString("en-US")} rows; this one has ${nRows.toLocaleString("en-US")}.`;
  }
  return undefined;
}

/** The `spec` the API takes: the ID column first, then every mapped column. Unmapped columns are left out. */
export function buildSpec(form: JobForm): JobSpec {
  const mappings: JobSpec["mappings"] = [{ source_column: form.idColumn, target_column: "id" }];
  for (const [column, target] of Object.entries(form.targets)) {
    if (target && column !== form.idColumn) mappings.push({ source_column: column, target_column: target as TargetColumn });
  }
  return {
    source_name: form.sourceName,
    mappings,
    matching_method: form.methods.matching,
    fusion_method: form.methods.fusion,
  };
}

// ---------- one company ----------

export type EntryFields = Record<keyof SingleEntry, string>;
export const ENTRY_FIELDS: { key: keyof EntryFields; label: string; maxLength: number; required?: boolean; hint?: string }[] = [
  { key: "name", label: "Company name", maxLength: 500, required: true },
  { key: "id", label: "Company ID", maxLength: 200, hint: "Optional. Left empty, the app makes one." },
  { key: "founded", label: "Founded", maxLength: 100, hint: "A date or a year, as a source would write it." },
  { key: "country", label: "Country", maxLength: 200 },
  { key: "city", label: "City", maxLength: 200 },
  { key: "industry", label: "Industry", maxLength: 200 },
  { key: "assets", label: "Assets", maxLength: 100, hint: "A number, such as 1200000000." },
  { key: "revenue", label: "Revenue", maxLength: 100, hint: "A number, such as 450000000." },
  { key: "keypeople", label: "Key people", maxLength: 2000, hint: "Names, as a source would write them." },
];
export const emptyEntry = (): EntryFields => ({ id: "", name: "", founded: "", country: "", city: "", industry: "", assets: "", revenue: "", keypeople: "" });

export function entryProblem(fields: EntryFields, sourceName: string, methods: Methods, caps?: Capabilities): string | undefined {
  if (!fields.name.trim()) return "Type the company's name.";
  if (!isValidSourceName(sourceName)) return `The source name is not valid. ${SOURCE_NAME_HELP}`;
  return methodsProblem(methods, 1, caps);
}

/** The API's request for one company: blank fields are left out. */
export function buildSingleRequest(fields: EntryFields, sourceName: string, methods: Methods): SingleJobRequest {
  const optional = (key: Exclude<keyof SingleEntry, "name">) => {
    const value = fields[key].trim();
    return value ? { [key]: value } : {};
  };
  const entry: SingleEntry = {
    name: fields.name.trim(),
    ...optional("id"),
    ...optional("founded"),
    ...optional("country"),
    ...optional("city"),
    ...optional("industry"),
    ...optional("assets"),
    ...optional("revenue"),
    ...optional("keypeople"),
  };
  return {
    source_name: sourceName,
    entry,
    matching_method: methods.matching,
    fusion_method: methods.fusion,
  };
}

// ---------- polling ----------

export const POLL_MS = 2000;

export type PollOptions<T> = {
  load: () => Promise<T>;
  onData: (data: T) => void;
  onError: (error: unknown) => void;
  /** Stop after this result. */
  isDone: (data: T) => boolean;
  /** Stop after this error (a job that does not exist will not appear by waiting). */
  stopOnError?: (error: unknown) => boolean;
  intervalMs?: number;
  isHidden?: () => boolean;
  /** Calls the listener when the tab's visibility changes; returns the way to stop listening. */
  subscribeVisibility?: (listener: () => void) => () => void;
};

const tabIsHidden = () => typeof document !== "undefined" && document.hidden;
function listenToVisibility(listener: () => void): () => void {
  if (typeof document === "undefined") return () => {};
  document.addEventListener("visibilitychange", listener);
  return () => document.removeEventListener("visibilitychange", listener);
}

/**
 * Loads now, then again `intervalMs` after each answer, until `isDone` says to stop. It never has two requests in
 * flight, and it waits while the tab is hidden and loads again when the tab is shown. Returns the function that stops it.
 */
export function startPolling<T>(options: PollOptions<T>): () => void {
  const { load, onData, onError, isDone, stopOnError, intervalMs = POLL_MS } = options;
  const isHidden = options.isHidden ?? tabIsHidden;
  const subscribe = options.subscribeVisibility ?? listenToVisibility;
  let stopped = false;
  let waitingForTab = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function stop() {
    stopped = true;
    if (timer !== undefined) clearTimeout(timer);
    unsubscribe();
  }

  async function tick() {
    timer = undefined;
    if (stopped) return;
    if (isHidden()) {
      waitingForTab = true;
      return;
    }
    try {
      const data = await load();
      if (stopped) return;
      onData(data);
      if (isDone(data)) return stop();
    } catch (error) {
      if (stopped) return;
      onError(error);
      if (stopOnError?.(error)) return stop();
    }
    timer = setTimeout(() => void tick(), intervalMs);
  }

  const unsubscribe = subscribe(() => {
    if (waitingForTab && !stopped && !isHidden()) {
      waitingForTab = false;
      void tick();
    }
  });
  void tick();
  return stop;
}

export type JobLoad = { job?: Job; error?: { message: string; status?: number; code?: string }; loading: boolean };

/** A job that is kept up to date while it runs: the first answer, then one every 2 s until it is final. */
export function useJob(jobId: string): JobLoad {
  const [state, setState] = useState<JobLoad>({ loading: true });
  useEffect(() => {
    setState({ loading: true });
    return startPolling<Job>({
      load: () => jobsApi.get(jobId),
      onData: (job) => setState({ job, loading: false }),
      onError: (error) =>
        setState((previous) => ({
          job: previous.job,
          loading: false,
          error:
            error instanceof ApiError
              ? { message: error.message, status: error.status, code: error.code }
              : { message: error instanceof Error ? error.message : String(error) },
        })),
      isDone: isFinal,
      stopOnError: (error) => error instanceof ApiError && ([404, 422].includes(error.status) || error.code === "jobs_disabled"),
    });
  }, [jobId]);
  return state;
}

/** The current time, refreshed every second while `active`. */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}
