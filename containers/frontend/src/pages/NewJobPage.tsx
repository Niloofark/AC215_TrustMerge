import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, type SourcePreview } from "../api/client";
import { jobsApi, type Capabilities } from "../api/jobs";
import type { ExtractResponse } from "../api/extract";
import { LoadError } from "../components/LoadError";
import { MethodPicker } from "../components/MethodPicker";
import { PasteTextJob } from "../components/PasteTextJob";
import { formatCount } from "../utils/format";
import { useApi } from "../utils/hooks";
import {
  ATTRIBUTES,
  ATTRIBUTE_LABEL,
  ENTRY_FIELDS,
  SOURCE_NAME_HELP,
  buildSingleRequest,
  buildSpec,
  defaultSourceName,
  emptyEntry,
  entryProblem,
  fileProblem,
  guessIdColumn,
  initialMethods,
  initialTargets,
  jobPath,
  newIdempotencyKey,
  newJobPath,
  normalizeMethods,
  publicCsvJevEstimate,
  submitErrorText,
  submitProblem,
  takePendingFile,
  unavailableReason,
  type EntryFields,
  type Methods,
} from "../utils/jobs";
import { entryFromExtract, evidenceFor, isPlainNumber, type ExtractEvidence } from "../utils/extract";

type ChosenFile = { file?: File; preview?: SourcePreview };

/** `/jobs/new`: start a job from a CSV file (its columns mapped to the schema) or from one company typed in. */
export function NewJobPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const requestedKind = params.get("kind");
  const capabilities = useApi(jobsApi.capabilities, []);
  const [chosen, setChosen] = useState<ChosenFile>(() => takePendingFile() ?? {});
  const [extracted, setExtracted] = useState<ExtractResponse>();
  const caps = capabilities.data;
  const textAvailable = !!caps?.jobs_available && !!caps.extract.available;
  const textRequestedUnavailable = requestedKind === "text" && !!caps?.jobs_available && !caps.extract.available;
  const demoAvailable = !!caps?.jev_demo;
  const tabs = [
    { kind: "file", label: "CSV file" },
    { kind: "company", label: "One company" },
    ...(textAvailable ? [{ kind: "text", label: "Paste text" }] as const : []),
    ...(demoAvailable ? [{ kind: "demo", label: "Jev demo" }] as const : []),
  ] as const;
  const publicLanding = caps?.browser_jobs && caps.matching.jev.available ? "company" : "demo";
  const defaultKind = demoAvailable && !requestedKind && !chosen.file ? publicLanding : "file";
  const kind = tabs.find((tab) => tab.kind === requestedKind)?.kind ?? defaultKind;

  return (
    <section className="new-job panel" aria-labelledby="new-job-title">
      <header className="panel-head">
        <h1 id="new-job-title" className="head-summary">Run the pipeline</h1>
      </header>
      <div className="panel-body">
        {capabilities.loading && !caps && <p className="hint" role="status">Checking the job queue…</p>}
        {capabilities.error && !caps && <LoadError what="what the server can do" message={capabilities.error} />}
        {caps && !caps.jobs_available && (
          <p className="notice" role="status">
            {caps.job_form_url
              ? <a className="button primary" href={caps.job_form_url}>Open job form</a>
              : <>Running the pipeline from the app is off. {unavailableReason(caps)} <Link to="/">Back to Sources</Link></>}
          </p>
        )}
        {caps?.jobs_available && (
          <>
            {caps.browser_jobs && (
              <p className="hint">Upload data you have permission to use. Use this browser to reopen your job and export its results.
                Uploads and results expire after 30 days.</p>
            )}
            {textRequestedUnavailable && <p className="notice notice-warn" role="status">{caps.extract.reason ?? "Reading pasted text is not available on this server."}</p>}
            <div className="tabs" role="tablist" aria-label="What to run">
              {tabs.map(({ kind: value, label }) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  id={`tab-${value}`}
                  aria-selected={kind === value}
                  aria-controls="job-form"
                  className={`tab${kind === value ? " is-selected" : ""}`}
                  onClick={() => navigate(value === "file" && demoAvailable ? "/jobs/new?kind=file" : newJobPath(value), { replace: true })}
                >
                  {label}
                </button>
              ))}
            </div>
            <div id="job-form" role="tabpanel" aria-labelledby={`tab-${kind}`} className="job-form">
              {kind === "demo" ? (
                <JevDemo />
              ) : kind === "company" ? (
                <CompanyJob caps={caps} />
              ) : kind === "text" ? (
                extracted ? (
                  <>
                    <PasteTextJob maxChars={caps.extract.max_chars} extracted={extracted} onExtracted={setExtracted} onStartOver={() => setExtracted(undefined)} />
                    <CompanyJob key={extracted.suggested_id} caps={caps} initial={entryFromExtract(extracted)} evidence={evidenceFor(extracted)} defaultSourceName="web_text" />
                  </>
                ) : (
                  <PasteTextJob maxChars={caps.extract.max_chars} onExtracted={setExtracted} onStartOver={() => setExtracted(undefined)} />
                )
              ) : chosen.file && chosen.preview ? (
                <FileJob
                  key={`${chosen.file.name}:${chosen.file.size}:${chosen.file.lastModified}`}
                  caps={caps}
                  file={chosen.file}
                  preview={chosen.preview}
                  onChooseAnother={() => setChosen({})}
                />
              ) : (
                <FilePicker caps={caps} onChosen={(file, preview) => setChosen({ file, preview })} />
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}

function JevDemo() {
  const navigate = useNavigate();
  const requestKey = useRequestKey();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(undefined);
    try {
      const job = await jobsApi.createJevDemo(requestKey.keyFor("jev-demo"));
      requestKey.done();
      navigate(jobPath(job.job_id));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="job-form-body" onSubmit={(event) => void submit(event)} aria-label="Run the Jev demo">
      <p>Match and combine records for a fictional company. The demo sends only built-in sample data to OpenRouter for Jev matching and fusion.</p>
      <SubmitRow busy={busy} error={error} />
    </form>
  );
}

/** Choose the CSV when the page was opened without one (a direct link, or a refresh that lost it). */
function FilePicker({ caps, onChosen }: { caps: Capabilities; onChosen: (file: File, preview: SourcePreview) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  async function pick(file: File | undefined) {
    if (!file || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      onChosen(file, await api.previewSource(file));
    } catch (err) {
      setError(submitErrorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="file-picker">
      <label className="field">
        <span>CSV file</span>
        <input type="file" accept=".csv,text/csv" disabled={busy} onChange={(event) => void pick(event.target.files?.[0])} />
      </label>
      <p className="hint" role="status">
        {busy
          ? "Reading the columns…"
          : `Up to ${Math.floor(caps.max_upload_bytes / 1_048_576)} MB, ${formatCount(caps.max_rows)} rows and ${caps.max_columns} columns. You map the columns next.`}
      </p>
      {error && <p className="notice notice-error" role="alert">Could not read the file: {error}</p>}
    </div>
  );
}

/** What went wrong with a submit, in the API's own words (its error codes come with a plain message). */
export function JobSubmitError({ error }: { error: unknown }) {
  return (
    <p className="notice notice-error" role="alert">
      The job did not start. {submitErrorText(error)}
    </p>
  );
}

/** A key per click, kept while the same request is retried after a failure, so a repeat never starts a second job. */
function useRequestKey() {
  const pending = useRef<{ fingerprint: string; key: string }>();
  return {
    keyFor(fingerprint: string) {
      if (pending.current?.fingerprint !== fingerprint) pending.current = { fingerprint, key: newIdempotencyKey() };
      return pending.current.key;
    },
    done() {
      pending.current = undefined;
    },
  };
}

function SourceNameField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="field">
      <span>Source name</span>
      <input value={value} onChange={(event) => onChange(event.target.value.trim().toLowerCase())} spellCheck={false} maxLength={40} />
      <span className="hint">The new source's name in the run. {SOURCE_NAME_HELP}</span>
    </label>
  );
}

function SubmitRow({ problem, busy, error }: { problem?: string; busy: boolean; error: unknown }) {
  return (
    <div className="submit-row">
      <button type="submit" className="button primary" disabled={!!problem || busy}>
        {busy ? "Starting…" : "Start the job"}
      </button>
      {problem && <p className="hint" role="status">{problem}</p>}
      {error !== undefined && <JobSubmitError error={error} />}
    </div>
  );
}

function FileJob({
  caps,
  file,
  preview,
  onChooseAnother,
}: {
  caps: Capabilities;
  file: File;
  preview: SourcePreview;
  onChooseAnother: () => void;
}) {
  const navigate = useNavigate();
  const [idColumn, setIdColumn] = useState(() => guessIdColumn(preview.columns));
  const [targets, setTargets] = useState<Record<string, string>>(() => initialTargets(preview.columns, guessIdColumn(preview.columns)));
  const [sourceName, setSourceName] = useState(() => defaultSourceName(preview.filename));
  const estimate = publicCsvJevEstimate(caps, preview.n_rows, file.size);
  const [methods, setMethods] = useState<Methods>(() => initialMethods(caps, preview.n_rows, estimate?.overBudget));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const requestKey = useRequestKey();

  const form = { idColumn, targets, sourceName, nRows: preview.n_rows, methods };
  const problem = fileProblem(file, preview, caps) ?? submitProblem(form, caps);
  const mapped = Object.entries(targets).filter(([column, target]) => target && column !== idColumn).length;
  const taken = (attribute: string, column: string) =>
    Object.entries(targets).some(([other, target]) => other !== column && other !== idColumn && target === attribute);

  function chooseId(column: string) {
    setIdColumn(column);
    setTargets((current) => ({ ...current, [column]: "" }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (problem || busy) return;
    const spec = buildSpec(form);
    const key = requestKey.keyFor(JSON.stringify([spec, file.name, file.size, file.lastModified]));
    setBusy(true);
    setError(undefined);
    try {
      const job = await jobsApi.createBatch(file, spec, key);
      requestKey.done();
      navigate(jobPath(job.job_id));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="job-form-body" onSubmit={(event) => void submit(event)} aria-label="Run the pipeline with this file">
      <p className="hint">
        <strong>{preview.filename}</strong> · {formatCount(preview.n_rows)} rows · {preview.n_columns} columns ·{" "}
        <button type="button" className="link-button" onClick={onChooseAnother}>Choose another file</button>
      </p>

      <label className="field">
        <span>Company ID column</span>
        <select value={idColumn} onChange={(event) => chooseId(event.target.value)} aria-describedby="id-hint">
          <option value="">Choose the ID column…</option>
          {preview.columns.map((column) => (
            <option key={column.name} value={column.name}>{column.name}</option>
          ))}
        </select>
        <span id="id-hint" className="hint">Every row needs an ID, and no two rows can share one.</span>
      </label>

      <div className="mapping-wrap">
        <table className="data-table mapping-table">
          <thead>
            <tr>
              <th scope="col">Column</th>
              <th scope="col">Sample values</th>
              <th scope="col">Maps to</th>
            </tr>
          </thead>
          <tbody>
            {preview.columns.map((column) => (
              <tr key={column.name}>
                <th scope="row" className="mono">{column.name}</th>
                <td className="samples">{column.sample_values.slice(0, 2).join(", ") || "—"}</td>
                <td>
                  {column.name === idColumn ? (
                    <strong>Company ID</strong>
                  ) : (
                    <select
                      aria-label={`${column.name} maps to`}
                      value={targets[column.name] ?? ""}
                      onChange={(event) => setTargets((current) => ({ ...current, [column.name]: event.target.value }))}
                    >
                      <option value="">Not mapped (dropped)</option>
                      {ATTRIBUTES.map((attribute) => (
                        <option key={attribute} value={attribute} disabled={taken(attribute, column.name)}>
                          {ATTRIBUTE_LABEL[attribute]}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        {mapped} {mapped === 1 ? "column is" : "columns are"} mapped to an attribute. Columns left as "Not mapped" are dropped: the pipeline never sees them.
      </p>

      <SourceNameField value={sourceName} onChange={setSourceName} />
      {estimate?.overBudget && (
        <p className="hint">This CSV may exceed the public Jev budget. Estimated input cost is US${estimate.matching.toFixed(3)} for matching
          and US${estimate.fusion.toFixed(3)} for fusion. The form starts with Splink and tuned rules. You can still select Jev.</p>
      )}
      <MethodPicker capabilities={caps} value={methods} onChange={(next) => setMethods(normalizeMethods(next))} disabled={busy} />
      <SubmitRow problem={problem} busy={busy} error={error} />
    </form>
  );
}

function CompanyJob({ caps, initial = emptyEntry(), evidence, defaultSourceName: initialSourceName = "single_entry" }: {
  caps: Capabilities;
  initial?: EntryFields;
  evidence?: ExtractEvidence;
  defaultSourceName?: string;
}) {
  const navigate = useNavigate();
  const [fields, setFields] = useState<EntryFields>(initial);
  const [sourceName, setSourceName] = useState(initialSourceName);
  const [methods, setMethods] = useState<Methods>(() => initialMethods(caps, 1));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const requestKey = useRequestKey();
  const invalidPastedAmount = evidence && (["assets", "revenue"] as const).find((key) => fields[key].trim() && !isPlainNumber(fields[key].trim()));
  const problem = invalidPastedAmount ? `${ATTRIBUTE_LABEL[invalidPastedAmount]} must be a plain number.` : entryProblem(fields, sourceName, methods, caps);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (problem || busy) return;
    const body = buildSingleRequest(fields, sourceName, methods);
    const key = requestKey.keyFor(JSON.stringify(body));
    setBusy(true);
    setError(undefined);
    try {
      const job = await jobsApi.createSingle(body, key);
      requestKey.done();
      navigate(jobPath(job.job_id));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="job-form-body" onSubmit={(event) => void submit(event)} aria-label="Run the pipeline with one company">
      <p className="hint">Type one company. It goes through the same pipeline as a file, with the three benchmark sources, and opens as a new run.</p>
      <div className="entry-grid">
        {ENTRY_FIELDS.map((field) => {
          const fieldEvidence = evidence?.[field.key];
          const amount = field.key === "assets" || field.key === "revenue";
          const entered = fields[field.key].trim();
          const edited = entered !== initial[field.key].trim();
          return <label key={field.key} className="field">
            <span>{field.label}{field.required ? " (required)" : ""}</span>
            <input
              value={fields[field.key]}
              required={field.required}
              maxLength={field.maxLength}
              onChange={(event) => setFields((current) => ({ ...current, [field.key]: event.target.value }))}
            />
            {fieldEvidence && (
              <span className="extract-evidence">
                From the text: “{fieldEvidence.quote}”
                {edited && " Edited"}
              </span>
            )}
            {amount && evidence && entered && !isPlainNumber(entered) && (
              <span className="notice notice-warn">This value is not a plain number. Edit it before starting the job.</span>
            )}
            {amount && fieldEvidence?.number && !edited && <span className="hint">Read as {fieldEvidence.number}</span>}
            {amount && fieldEvidence && !fieldEvidence.number && !entered && (
              <span className="notice notice-warn">Enter a plain number if you can verify the amount.</span>
            )}
            {field.key === "keypeople" && evidence && <span className="hint">Separate names with ;</span>}
            {field.hint && <span className="hint">{field.hint}</span>}
          </label>
        })}
      </div>
      <SourceNameField value={sourceName} onChange={setSourceName} />
      <MethodPicker capabilities={caps} value={methods} onChange={(next) => setMethods(normalizeMethods(next))} disabled={busy} />
      <SubmitRow problem={problem} busy={busy} error={error} />
    </form>
  );
}
