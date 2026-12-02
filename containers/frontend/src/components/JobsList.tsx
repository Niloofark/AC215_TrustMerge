import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { SourcePreview } from "../api/client";
import { jobsApi, type Capabilities, type Job, type JobPage, type JobState } from "../api/jobs";
import { formatCount, formatDateTime } from "../utils/format";
import { useApi } from "../utils/hooks";
import { chunkText, isFinal, jobPath, newJobPath, rememberPendingFile, unavailableReason } from "../utils/jobs";
import { LoadError } from "./LoadError";
import { Pager } from "./Pager";

export const PAGE_SIZE = 10;
const REFRESH_MS = 5000;
const STATE_LABEL: Record<JobState, string> = { queued: "Queued", running: "Running", succeeded: "Succeeded", failed: "Failed" };
const STATE_TONE: Record<JobState, string> = { queued: "wait", running: "run", succeeded: "ok", failed: "fail" };

export function StatePill({ state }: { state: JobState }) {
  return <span className={`pill pill-${STATE_TONE[state]}`}>{STATE_LABEL[state]}</span>;
}

/**
 * The Sources page's way into the job flow. With jobs available: a link to start one (with the previewed file, when
 * there is one) and one for a single company. Otherwise only one line that says why, so a clone with jobs off looks finished.
 */
export function JobEntryPoints({
  capabilities,
  loading = false,
  failed = false,
  file,
  preview,
}: {
  capabilities?: Capabilities;
  loading?: boolean;
  failed?: boolean;
  file?: File;
  preview?: SourcePreview;
}) {
  if (loading && !capabilities) return null;
  if (capabilities?.job_form_url && !capabilities.jobs_enabled) {
    return <p><a className="button primary" href={capabilities.job_form_url}>Submit a job</a></p>;
  }
  if (!capabilities?.jobs_available) {
    const reason = capabilities ? unavailableReason(capabilities) : failed ? "The job queue could not be checked." : "";
    return <p className="hint jobs-reason">Running the pipeline from the app is off. {reason}</p>;
  }
  return (
    <section className="job-entry" aria-labelledby="job-entry-title">
      <h2 id="job-entry-title" className="label">Run the pipeline</h2>
      <p className="hint">Add a CSV file or one company to the benchmark sources. The result opens as a new run.</p>
      <div className="actions">
        {file && preview ? (
          <Link className="button primary" to={newJobPath("file")} onClick={() => rememberPendingFile(file, preview)}>
            Run the pipeline with this file
          </Link>
        ) : (
          <Link className="button" to={capabilities.jev_demo ? "/jobs/new?kind=file" : newJobPath("file")}>A CSV file</Link>
        )}
        <Link className="button" to={newJobPath("company")}>One company</Link>
        {capabilities.extract.available && <Link className="button" to={newJobPath("text")}>Paste text</Link>}
      </div>
    </section>
  );
}

/** The newest jobs, with a state filter and paging. It refreshes by itself while a job is still going. */
export function JobsList() {
  const [offset, setOffset] = useState(0);
  const [state, setState] = useState<JobState | "">("");
  const jobs = useApi(() => jobsApi.list({ limit: PAGE_SIZE, offset, state: state || undefined }), [offset, state]);
  const reload = useRef(jobs.reload);
  useEffect(() => {
    reload.current = jobs.reload;
  });
  const going = jobs.data?.items.some((job) => !isFinal(job)) ?? false;
  useEffect(() => {
    if (!going) return;
    const timer = setInterval(() => {
      if (!document.hidden) reload.current();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [going]);
  return (
    <JobsTable
      page={jobs.data}
      loading={jobs.loading}
      error={jobs.error}
      offset={offset}
      state={state}
      onOffset={setOffset}
      onState={(next) => {
        setState(next);
        setOffset(0);
      }}
    />
  );
}

export function JobsTable({
  page,
  loading,
  error,
  offset,
  state,
  onOffset,
  onState,
}: {
  page?: JobPage;
  loading: boolean;
  error?: string;
  offset: number;
  state: JobState | "";
  onOffset: (offset: number) => void;
  onState: (state: JobState | "") => void;
}) {
  return (
    <section className="recent-jobs" aria-labelledby="recent-jobs-title">
      <div className="table-tools">
        <h2 id="recent-jobs-title" className="label">Recent jobs</h2>
        <label className="field inline-field">
          <span>State</span>
          <select value={state} onChange={(event) => onState(event.target.value as JobState | "")}>
            <option value="">All</option>
            {(Object.keys(STATE_LABEL) as JobState[]).map((value) => (
              <option key={value} value={value}>{STATE_LABEL[value]}</option>
            ))}
          </select>
        </label>
      </div>
      {error && <LoadError what="the jobs" message={error} />}
      {loading && !page && <p className="hint" role="status">Loading jobs…</p>}
      {page && page.items.length === 0 && (
        <p className="hint" role="status">
          {state ? `No ${STATE_LABEL[state].toLowerCase()} jobs.` : "No jobs yet. Start one with a CSV file or one company."}
        </p>
      )}
      {page && page.items.length > 0 && (
        <>
          <div className="table-wrap">
            <table className="data-table jobs-table">
              <thead>
                <tr>
                  <th scope="col">Source</th>
                  <th scope="col" className="num">Rows</th>
                  <th scope="col">State</th>
                  <th scope="col">Created</th>
                  <th scope="col"><span className="visually-hidden">Open</span></th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((job) => (
                  <JobRow key={job.job_id} job={job} />
                ))}
              </tbody>
            </table>
          </div>
          <Pager offset={offset} limit={PAGE_SIZE} total={page.total} onChange={onOffset} />
        </>
      )}
    </section>
  );
}

function JobRow({ job }: { job: Job }) {
  const progress = job.state === "running" ? chunkText(job) : undefined;
  return (
    <tr>
      <th scope="row">
        {job.source_name}
        <span className="cell-note">{job.filename ?? "one company"}</span>
      </th>
      <td className="num">{formatCount(job.n_rows)}</td>
      <td>
        <StatePill state={job.state} />
        {progress && <span className="cell-note">{progress}</span>}
      </td>
      <td>{formatDateTime(job.created_at)}</td>
      <td><Link to={jobPath(job.job_id)}>Open</Link></td>
    </tr>
  );
}
