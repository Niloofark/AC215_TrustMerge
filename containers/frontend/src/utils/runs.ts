import type { RunInfo } from "../api/client";

type RunChoice = Pick<RunInfo, "run_id" | "method" | "created_at" | "is_sample"> &
  Partial<Pick<RunInfo, "added_source" | "started_from">>;

function createdTime(run: RunChoice): number {
  const time = run.created_at ? Date.parse(run.created_at) : NaN;
  return Number.isNaN(time) ? -Infinity : time;
}

/** A run of the upload pipeline (a source added from the app or the terminal): its run.json names the added
 * source, and its ID is `upload-<time>-<id>`. */
export function isUploadRun(run: Pick<RunInfo, "run_id"> & Partial<Pick<RunInfo, "added_source">>): boolean {
  return run.run_id.startsWith("upload-") || !!run.added_source;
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

/** The run picker's text. A run's method names its kind and time ("Fusion calibrated · … · 09 Nov 22:15 UTC"), so the
 * run id stays out of it, where it cut the text off; `runTitle` holds the id. */
export function runLabel(run: RunChoice): string {
  const added = run.added_source ? ` · adds ${run.added_source}${run.started_from === "app" ? " (from the app)" : ""}` : "";
  return `${run.method}${added}${run.is_sample ? " (sample)" : ""}`;
}

/** What shows on hovering a run in the picker: the id that tells two runs of the same method apart. */
export function runTitle(run: Pick<RunChoice, "run_id">): string {
  return run.run_id;
}
