import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, readScores, type SourcePreview } from "../api/client";
import { jobsApi } from "../api/jobs";
import { JobEntryPoints, JobsList } from "../components/JobsList";
import { LoadError } from "../components/LoadError";
import { SourceUpload } from "../components/SourceUpload";
import { columnsForSource } from "../data/sourceCatalog";
import { formatAccuracy, formatCount, formatDateTime } from "../utils/format";
import { useApi } from "../utils/hooks";
import { parseThreshold, runPagePath, withRun } from "../utils/routes";
import { defaultRun as newestRun, runLabel, runTitle } from "../utils/runs";

type DisplayColumn = {
  name: string;
  attribute: string | null;
  examples: string[];
  score?: number;
};

export function SourcesPage() {
  const [params, setParams] = useSearchParams();
  const [selectedSource, setSelectedSource] = useState<string>();
  const [preview, setPreview] = useState<SourcePreview>();
  const [previewFile, setPreviewFile] = useState<File>();
  const threshold = parseThreshold(params.get("threshold"));
  const runs = useApi(api.runs, []);
  const schema = useApi(api.schema, []);
  const capabilities = useApi(jobsApi.capabilities, []);
  const titleOf = (name: string) =>
    name === "id" ? "Company ID" : schema.data?.find((attribute) => attribute.name === name)?.title ?? name;

  const defaultRun = newestRun(runs.data);
  const runId = params.get("run") ?? defaultRun?.run_id;
  const summary = useApi(() => (runId ? api.summary(runId, threshold) : Promise.resolve(undefined)), [runId, threshold]);
  const selectRun = (id: string) => setParams((current) => withRun(current, id), { replace: true });
  useEffect(() => {
    if (!params.get("run") && defaultRun) setParams((current) => withRun(current, defaultRun.run_id), { replace: true });
  }, [params, defaultRun, setParams]);

  // Do not label a previous run's sources with a newly selected run's name.
  const run = summary.data?.run_id === runId ? summary.data : undefined;
  const sourceOrder = ["forbes", "dbpedia", "fullcontact"];
  const sources = [...(run?.sources ?? [])].sort((a, b) => {
    const rank = (name: string) => {
      const index = sourceOrder.indexOf(name.toLowerCase().replace(/\.csv$/, ""));
      return index < 0 ? sourceOrder.length : index;
    };
    return rank(a.name) - rank(b.name);
  });
  const selectedIsPreview = selectedSource === "preview" && !!preview;
  const selected = sources.find((source) => `source:${source.name}` === selectedSource) ?? sources[0];
  const referenceColumns = selected ? columnsForSource(selected) : undefined;
  const selectedIsAdded = !selectedIsPreview && !!selected?.columns?.length;
  const columns: DisplayColumn[] | undefined = selectedIsPreview
    ? preview?.columns.map((column) => ({
        name: column.name,
        attribute: column.suggested_attribute,
        examples: column.sample_values,
        score: column.score,
      }))
    : referenceColumns;
  const selectedFilename = selectedIsPreview ? preview?.filename : selected ? sourceFilename(selected.name) : undefined;
  const totalRecords = sources.reduce((count, source) => count + source.n_records, 0);
  const scores = readScores(run?.scores ?? null);
  const knownSources = sources.filter((source) => columnsForSource(source));

  function receivePreview(value: SourcePreview, file: File) {
    setPreview(value);
    setPreviewFile(file);
    setSelectedSource("preview");
  }
  const jobsVisible = capabilities.data?.jobs_enabled === true && capabilities.data.queue_reachable;

  return (
    <section className="sources panel" aria-labelledby="sources-title">
      <header className="panel-head">
        <h1 id="sources-title" className="visually-hidden">Sources</h1>
        <p className="head-summary">
          {run ? `${sources.length} ${sources.length === 1 ? "source" : "sources"} · ${formatCount(totalRecords)} records` : "Sources"}
        </p>
        <label className="field inline-field run-selector">
          <span>Run</span>
          <select value={runId ?? ""} disabled={!runs.data?.length} onChange={(event) => selectRun(event.target.value)}>
            {!runs.data?.length && <option value="">{runs.loading ? "Loading…" : "No runs available"}</option>}
            {runId && !!runs.data?.length && !runs.data.some((option) => option.run_id === runId) && (
              <option value={runId}>{runId}</option>
            )}
            {runs.data?.map((option) => (
              <option key={option.run_id} value={option.run_id} title={runTitle(option)}>{runLabel(option)}</option>
            ))}
          </select>
        </label>
      </header>

      <div className="panel-body">
        {runs.error && <LoadError what="runs" message={runs.error} />}
        {summary.error && <LoadError what="the run summary" message={summary.error} />}
        {runs.loading && !runs.data && <p className="hint" role="status">Loading runs…</p>}
        {summary.loading && runId && !run && <p className="hint" role="status">Loading sources…</p>}
        {!runs.loading && runs.data?.length === 0 && <p className="notice">No pipeline runs are available yet. You can still preview a source below.</p>}

        <div className="sources-grid">
          <div className="source-column">
            <ul className="source-list" aria-label="Sources">
              {sources.map((source) => {
                const metadata = columnsForSource(source);
                const isSelected = !selectedIsPreview && source.name === selected?.name;
                return (
                  <li key={source.name}>
                    <button
                      type="button"
                      className={`source-card${isSelected ? " is-selected" : ""}`}
                      aria-pressed={isSelected}
                      onClick={() => setSelectedSource(`source:${source.name}`)}
                    >
                      <span className="source-name">{sourceFilename(source.name)}</span>
                      <span className="source-state">✓ loaded</span>
                      <span className="source-meta">
                        {formatCount(source.n_records)} records
                        {metadata ? ` · ${metadata.filter((column) => column.attribute).length} of ${metadata.length} reference columns mapped` : " · Reference columns unavailable"}
                      </span>
                    </button>
                  </li>
                );
              })}
              {preview && (
                <li>
                  <button
                    type="button"
                    className={`source-card is-preview${selectedIsPreview ? " is-selected" : ""}`}
                    aria-pressed={selectedIsPreview}
                    onClick={() => setSelectedSource("preview")}
                  >
                    <span className="source-name">{preview.filename}</span>
                    <span className="source-state">preview</span>
                    <span className="source-meta">
                      {formatCount(preview.n_rows)} rows · {preview.columns.filter((column) => column.suggested_attribute).length} of {preview.n_columns} columns mapped
                    </span>
                  </button>
                </li>
              )}
            </ul>
            {run && sources.length === 0 && <p className="hint">This run has no loaded sources.</p>}
            <SourceUpload onPreview={receivePreview} />
            <JobEntryPoints
              capabilities={capabilities.data}
              loading={capabilities.loading}
              failed={!!capabilities.error}
              file={selectedIsPreview ? previewFile : undefined}
              preview={selectedIsPreview ? preview : undefined}
            />
          </div>

          <section className="mapping-column" aria-labelledby="mapping-title">
            <h2 id="mapping-title" className="label">
              {selectedFilename ? `${selectedIsPreview || selectedIsAdded ? "Columns" : "Reference columns"} in ${selectedFilename}` : "Source columns"}
            </h2>
            {columns ? (
              <>
                <div className="mapping-wrap">
                  <table className="data-table mapping-table">
                    <thead>
                      <tr>
                        <th scope="col">Column</th>
                        {!selectedIsAdded && <th scope="col">{selectedIsPreview ? "Sample values" : "Reference examples"}</th>}
                        <th scope="col">Target attribute</th>
                      </tr>
                    </thead>
                    <tbody>
                      {columns.map((column) => (
                        <tr key={column.name}>
                          <th scope="row" className="mono">{column.name}</th>
                          {!selectedIsAdded && <td className="samples">{column.examples.slice(0, 2).join(", ") || "—"}</td>}
                          <td>
                            {column.attribute ? (
                              <>{titleOf(column.attribute)}{column.score !== undefined && <span className="mapping-score"> ({column.score.toFixed(2)})</span>}</>
                            ) : <span className="muted"><em>not mapped</em></span>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="hint">
                  {selectedIsPreview
                    ? "Suggested mappings use the uploaded file’s column names."
                    : selectedIsAdded
                      ? "This run added this source through the upload pipeline: its own columns and the mapping it ran with."
                      : "Reference examples and mappings are from the bundled MaDI base files; they do not show this run’s rows."}
                </p>
              </>
            ) : (
              <p className="hint">{selected ? "No reference schema is available for this source. Preview its CSV to inspect the actual columns." : "Select a source or preview a CSV to see its columns."}</p>
            )}
            {selectedIsPreview && preview && preview.unmapped_required.length > 0 && (
              <p className="notice notice-warn">No column maps to: {preview.unmapped_required.map(titleOf).join(", ")}.</p>
            )}
          </section>
        </div>

        <section className="schema-overview" aria-labelledby="schema-title">
          <h2 className="label" id="schema-title">Reference columns mapped to target schema:</h2>
          {schema.error && <LoadError what="the schema" message={schema.error} />}
          {schema.loading && !schema.data && <p className="hint" role="status">Loading target schema…</p>}
          <ul className="schema-chips">
            {schema.data?.map((attribute) => {
              const mapped = knownSources.filter((source) => columnsForSource(source)?.some((column) => column.attribute === attribute.name));
              const mappingNames = mapped.map((source) => `${source.name}: ${columnsForSource(source)?.find((column) => column.attribute === attribute.name)?.name}`);
              return (
                <li
                  key={attribute.name}
                  className={`schema-chip${mapped.length < 2 ? " is-thin" : ""}`}
                  title={`${attribute.description} Reference mapping: ${mappingNames.join(" · ") || "no source"}`}
                >
                  {attribute.title}<span>{mapped.length}/{knownSources.length}</span>
                </li>
              );
            })}
          </ul>
          {knownSources.length !== sources.length && <p className="hint">Coverage includes the {knownSources.length} sources with a known mapping.</p>}
        </section>

        {jobsVisible && <JobsList />}

        {run && (
          <Link className="button primary block" to={runPagePath(run.run_id, "review", threshold)}>
            Review this run
          </Link>
        )}

        {run && (
          <details className="supplementary">
            <summary>Run details{scores.length > 0 ? " and benchmark accuracy" : ""}</summary>
            <p className="hint">{run.description}</p>
            <dl className="facts">
              <div><dt>Companies</dt><dd>{formatCount(run.n_entities)}</dd></div>
              <div><dt>Values</dt><dd>{formatCount(run.n_cells)}</dd></div>
              {run.created_at && <div><dt>Created</dt><dd>{formatDateTime(run.created_at)}</dd></div>}
              <div><dt>Run id</dt><dd>{run.run_id}</dd></div>
            </dl>
            {scores.length > 0 && (
              <>
                <p className="hint">Benchmark accuracy: share of MaDI-Bench gold values the run got right, per split.</p>
                <div className="table-wrap">
                  <table className="data-table scores-table">
                    <thead>
                      <tr>
                        <th scope="col">Attribute</th>
                        {scores.map((score) => <th key={score.split} scope="col" className="num">{score.split === "validation" ? "Validation" : "Test"}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="total-row">
                        <th scope="row">All attributes</th>
                        {scores.map((score) => <td key={score.split} className="num">{formatAccuracy(score.overall)}</td>)}
                      </tr>
                      {run.attributes.map((attribute) => (
                        <tr key={attribute}>
                          <th scope="row">{titleOf(attribute)}</th>
                          {scores.map((score) => <td key={score.split} className="num">{attribute in score.perAttribute ? formatAccuracy(score.perAttribute[attribute]) : "–"}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </details>
        )}
      </div>
    </section>
  );
}

function sourceFilename(name: string) {
  return name.endsWith(".csv") ? name : `${name}.csv`;
}
