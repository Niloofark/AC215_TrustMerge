import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { jobsApi, type Job } from "../api/jobs";
import { LoadError } from "../components/LoadError";
import { StatePill } from "../components/JobsList";
import { formatCount, formatDateTime } from "../utils/format";
import {
  STAGE_LABEL,
  chunkText,
  elapsedMs,
  formatDuration,
  isFinal,
  jobErrorText,
  jobPath,
  newIdempotencyKey,
  shortId,
  stageSteps,
  submitErrorText,
  useJob,
  useNow,
  type JobLoad,
  type StepStatus,
} from "../utils/jobs";
import { runPagePath } from "../utils/routes";

/** `/jobs/:jobId`: where a job is, kept up to date while it runs. The id is in the URL, so a refresh finds it again. */
export function JobPage() {
  const { jobId = "" } = useParams();
  const loaded = useJob(jobId);
  const now = useNow(!!loaded.job && !isFinal(loaded.job));
  const navigate = useNavigate();
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string>();
  const retryKey = useRef<string>();

  async function retry() {
    if (retrying) return;
    // One key per click; a retry of the same request after a network failure keeps it.
    retryKey.current ??= newIdempotencyKey();
    setRetrying(true);
    setRetryError(undefined);
    try {
      const next = await jobsApi.retry(jobId, retryKey.current);
      retryKey.current = undefined;
      navigate(jobPath(next.job_id));
    } catch (error) {
      setRetryError(submitErrorText(error));
    } finally {
      setRetrying(false);
    }
  }

  return <JobView jobId={jobId} loaded={loaded} now={now} onRetry={retry} retrying={retrying} retryError={retryError} />;
}

export function JobView({
  jobId,
  loaded,
  now,
  onRetry,
  retrying = false,
  retryError,
}: {
  jobId: string;
  loaded: JobLoad;
  now: number;
  onRetry: () => void;
  retrying?: boolean;
  retryError?: string;
}) {
  const { job, error, loading } = loaded;
  return (
    <section className="job panel" aria-labelledby="job-title">
      <header className="panel-head job-head">
        <h1 id="job-title" className="head-summary">Job {shortId(jobId)}</h1>
        {job && <StatePill state={job.state} />}
      </header>
      <div className="panel-body">
        {loading && !job && !error && <p className="hint" role="status">Loading the job…</p>}
        {error && !job && <NoJob error={error} />}
        {error && job && (
          <p className="notice notice-warn" role="status">Could not refresh the job: {error.message}. Trying again.</p>
        )}
        {job && <JobDetails job={job} now={now} onRetry={onRetry} retrying={retrying} retryError={retryError} />}
        <p><Link to="/">Back to Sources</Link></p>
      </div>
    </section>
  );
}

function NoJob({ error }: { error: NonNullable<JobLoad["error"]> }) {
  if (error.status === 404 || error.status === 422) {
    return (
      <div className="empty">
        <h2>This job does not exist</h2>
        <p className="hint">No job has this id. Check the link, or find the job under Recent jobs on the Sources page.</p>
      </div>
    );
  }
  if (error.code === "jobs_disabled") return <p className="notice">Background jobs are turned off on this server.</p>;
  return <LoadError what="the job" message={error.message} />;
}

function JobDetails({
  job,
  now,
  onRetry,
  retrying,
  retryError,
}: {
  job: Job;
  now: number;
  onRetry: () => void;
  retrying: boolean;
  retryError?: string;
}) {
  const final = isFinal(job);
  const progress = chunkText(job);
  return (
    <>
      <p className="job-summary" role="status">{summary(job)}</p>
      <ol className="stages" aria-label="Pipeline stages">
        {stageSteps(job).map((step) => (
          <li key={step.stage} className={`stage is-${step.status}`} aria-current={step.status === "current" ? "step" : undefined}>
            <span className="stage-mark" aria-hidden="true">{MARK[step.status]}</span>
            <span className="stage-body">
              <span className="stage-label">{step.label}<span className="visually-hidden"> ({STATUS_WORD[step.status]})</span></span>
              {step.stage === "matching" && progress && <span className="stage-note">{progress}</span>}
            </span>
          </li>
        ))}
      </ol>
      <p className="hint">
        {final ? "Took" : "Elapsed"} {formatDuration(elapsedMs(job, now))}
        {!final && ". This page updates by itself."}
      </p>

      {job.state === "failed" && (
        <div className="notice notice-error job-failure" role="alert">
          <strong>The job failed while it was {job.stage === "queued" ? "waiting to start" : STAGE_LABEL[job.stage].toLowerCase()}.</strong>
          <span>{jobErrorText(job.error)}</span>
          {job.retry_available !== false && (
            <div className="actions">
              <button type="button" className="button primary" onClick={onRetry} disabled={retrying}>
                {retrying ? "Retrying…" : "Retry"}
              </button>
            </div>
          )}
          {retryError && <span role="alert">Could not retry: {retryError}</span>}
        </div>
      )}

      {job.state === "succeeded" && job.run_id && (
        <div className="notice notice-ok job-success">
          <strong>The run is ready.</strong>
          <div className="actions">
            <Link className="button primary" to={runPagePath(job.run_id, "review")}>Open the run</Link>
            <Link className="button" to={runPagePath(job.run_id, "export")}>Export it</Link>
          </div>
        </div>
      )}

      <dl className="facts">
        <div><dt>Source</dt><dd>{job.source_name}</dd></div>
        <div><dt>{job.input_kind === "batch" ? "File" : "Input"}</dt><dd>{job.filename ?? "One company"}</dd></div>
        <div><dt>Rows</dt><dd>{formatCount(job.n_rows)}</dd></div>
        <div><dt>Matching</dt><dd>{METHOD_LABEL[job.matching_method]}</dd></div>
        <div><dt>Fusion</dt><dd>{METHOD_LABEL[job.fusion_method]}</dd></div>
        <div><dt>Created</dt><dd>{formatDateTime(job.created_at)}</dd></div>
        <div><dt>Job id</dt><dd className="mono">{job.job_id}</dd></div>
        {job.retry_of && <div><dt>Retry of</dt><dd><Link className="mono" to={jobPath(job.retry_of)}>{shortId(job.retry_of)}</Link></dd></div>}
        {job.run_id && <div><dt>Run id</dt><dd className="mono">{job.run_id}</dd></div>}
      </dl>
    </>
  );
}

const MARK: Record<StepStatus, string> = { done: "✓", current: "●", pending: "○", failed: "✕" };
const STATUS_WORD: Record<StepStatus, string> = { done: "done", current: "in progress", pending: "not started", failed: "failed" };
const METHOD_LABEL: Record<string, string> = {
  splink: "Splink",
  jev: "Jev",
  tuned: "Tuned rules",
  calibrated: "Calibrated model",
};

function summary(job: Job): string {
  if (job.state === "queued") return "Waiting for a worker to pick it up.";
  if (job.state === "running") return `Running: ${STAGE_LABEL[job.stage].toLowerCase()}.`;
  if (job.state === "succeeded") return "Finished. The run can be reviewed now.";
  return "Stopped with an error.";
}
