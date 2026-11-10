import type { RunInfo } from "../api/client";

type RunChoice = Pick<RunInfo, "run_id" | "method" | "created_at" | "is_sample">;

function createdTime(run: RunChoice): number {
  const time = run.created_at ? Date.parse(run.created_at) : NaN;
  return Number.isNaN(time) ? -Infinity : time;
}

/** Runs of the upload pipeline (a source added from the app or the terminal) are named `upload-<time>-<id>`. */
export function isUploadRun(run: Pick<RunInfo, "run_id">): boolean {
  return run.run_id.startsWith("upload-");
}

/** The newest pipeline run, so the app opens on what `scripts/pipeline.sh run` just wrote; the sample only when nothing else exists.
 * A run that added a source through the upload pipeline is never the default: anyone with the API's URL can make one. */
export function defaultRun<T extends RunChoice>(runs: T[] | undefined): T | undefined {
  if (!runs?.length) return undefined;
  const team = runs.filter((run) => !isUploadRun(run));
  const pipeline = team.filter((run) => !run.is_sample);
  if (!pipeline.length) return team[0] ?? runs[0];
  return pipeline.reduce((newest, run) => (createdTime(run) > createdTime(newest) ? run : newest));
}

/** Fusion runs share a method name, so the run id tells them apart. */
export function runLabel(run: RunChoice): string {
  return `${run.method} · ${run.run_id}${run.is_sample ? " (sample)" : ""}`;
}
