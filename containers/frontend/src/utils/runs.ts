import type { RunInfo } from "../api/client";

type RunChoice = Pick<RunInfo, "run_id" | "method" | "created_at" | "is_sample">;

function createdTime(run: RunChoice): number {
  const time = run.created_at ? Date.parse(run.created_at) : NaN;
  return Number.isNaN(time) ? -Infinity : time;
}

/** The newest pipeline run, so the app opens on what `scripts/pipeline.sh run` just wrote; the sample only when nothing else exists. */
export function defaultRun<T extends RunChoice>(runs: T[] | undefined): T | undefined {
  if (!runs?.length) return undefined;
  const pipeline = runs.filter((run) => !run.is_sample);
  if (!pipeline.length) return runs[0];
  return pipeline.reduce((newest, run) => (createdTime(run) > createdTime(newest) ? run : newest));
}

/** Fusion runs share a method name, so the run id tells them apart. */
export function runLabel(run: RunChoice): string {
  return `${run.method} · ${run.run_id}${run.is_sample ? " (sample)" : ""}`;
}
