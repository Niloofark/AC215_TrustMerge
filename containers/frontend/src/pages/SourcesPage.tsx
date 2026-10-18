import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, readScores } from "../api/client";
import { LoadError } from "../components/LoadError";
import { SourceUpload } from "../components/SourceUpload";
import { formatAccuracy, formatCount, formatDateTime } from "../utils/format";
import { useApi } from "../utils/hooks";
import { parseThreshold, runPagePath } from "../utils/routes";

export function SourcesPage() {
  const [params, setParams] = useSearchParams();
  const threshold = parseThreshold(params.get("threshold"));
  const runs = useApi(api.runs, []);
  const schema = useApi(api.schema, []);
  const titleOf = (name: string) => schema.data?.find((attribute) => attribute.name === name)?.title ?? name;

  // Default to the first full (non-sample) run until the user picks one.
  const defaultRun = runs.data?.find((run) => !run.is_sample) ?? runs.data?.[0];
  const runId = params.get("run") ?? defaultRun?.run_id;
  const summary = useApi(() => (runId ? api.summary(runId, threshold) : Promise.resolve(undefined)), [runId, threshold]);

  const selectRun = (id: string) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set("run", id);
        return next;
      },
      { replace: true },
    );
  useEffect(() => {
    if (!params.get("run") && defaultRun) selectRun(defaultRun.run_id);
  }, [params, defaultRun]);

  const run = summary.data;
  const largestSource = Math.max(1, ...(run?.sources.map((source) => source.n_records) ?? []));
  const scores = readScores(run?.scores ?? null);

  return (
    <div className="sources">
      <header className="page-head">
        <h1>Sources</h1>
        <p className="page-sub">Pick a pipeline run, check what it loaded, and preview new source files.</p>
      </header>

      {runs.error && <LoadError what="runs" message={runs.error} />}
      {summary.error && <LoadError what="the run summary" message={summary.error} />}

      <section className="run-panel" aria-label="Selected run">
        <div className="run-pick">
          <label className="field">
            <span>Run</span>
            <select value={runId ?? ""} onChange={(event) => selectRun(event.target.value)}>
              {runs.data?.map((option) => (
                <option key={option.run_id} value={option.run_id}>
                  {option.method}
                </option>
              ))}
            </select>
          </label>
          {run && (
            <>
              <p className="run-description">{run.description}</p>
              <dl className="facts">
                <div>
                  <dt>Companies</dt>
                  <dd>{formatCount(run.n_entities)}</dd>
                </div>
                <div>
                  <dt>Values</dt>
                  <dd>{formatCount(run.n_cells)}</dd>
                </div>
                {run.created_at && (
                  <div>
                    <dt>Created</dt>
                    <dd>{formatDateTime(run.created_at)}</dd>
                  </div>
                )}
                <div>
                  <dt>Run id</dt>
                  <dd>{run.run_id}</dd>
                </div>
              </dl>
            </>
          )}
        </div>
        {run && (
          <div className="run-action">
            <Link className="button primary large" to={runPagePath(run.run_id, "review", threshold ?? run.threshold)}>
              Review this run
            </Link>
            <p className="hint">
              Matching and reconciliation run in the pipeline containers, which write each run to{" "}
              <code>data/runs/</code>. Starting a run from this screen is planned for MS3.
            </p>
          </div>
        )}
      </section>

      <div className="sources-grid">
        <div className="stack">
          <section className="section" aria-labelledby="loaded-title">
            <h2 id="loaded-title">Loaded sources</h2>
            {run && (
              <table className="data-table source-table">
                <thead>
                  <tr>
                    <th scope="col">Source</th>
                    <th scope="col" className="num">
                      Records
                    </th>
                    <th scope="col">
                      <span className="visually-hidden">Relative size</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {run.sources.map((source) => (
                    <tr key={source.name}>
                      <th scope="row">{source.name}</th>
                      <td className="num">{formatCount(source.n_records)}</td>
                      <td className="bar-cell">
                        <span className="size-bar" style={{ width: `${(source.n_records / largestSource) * 100}%` }} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
          <SourceUpload titleOf={titleOf} />
        </div>

        <div className="stack">
          <section className="section" aria-labelledby="schema-title">
            <h2 id="schema-title">Target schema</h2>
            {schema.error && <LoadError what="the schema" message={schema.error} />}
            <ul className="schema-list">
              {schema.data?.map((attribute) => (
                <li key={attribute.name}>
                  <p className="schema-name">
                    <strong>{attribute.title}</strong>
                    <span className="muted">
                      {attribute.name}, {attribute.type}
                    </span>
                    {!attribute.required && <span className="tag">optional</span>}
                  </p>
                  <p className="schema-description">{attribute.description}</p>
                </li>
              ))}
            </ul>
          </section>

          {scores.length > 0 && run && (
            <section className="section" aria-labelledby="scores-title">
              <h2 id="scores-title">Benchmark accuracy</h2>
              <p className="hint">Share of MaDI-Bench gold values the run got right, per split.</p>
              <table className="data-table scores-table">
                <thead>
                  <tr>
                    <th scope="col">Attribute</th>
                    {scores.map((score) => (
                      <th key={score.split} scope="col" className="num">
                        {score.split === "validation" ? "Validation" : "Test"}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr className="total-row">
                    <th scope="row">All attributes</th>
                    {scores.map((score) => (
                      <td key={score.split} className="num">
                        {formatAccuracy(score.overall)}
                      </td>
                    ))}
                  </tr>
                  {run.attributes.map((attribute) => (
                    <tr key={attribute}>
                      <th scope="row">{titleOf(attribute)}</th>
                      {scores.map((score) => (
                        <td key={score.split} className="num">
                          {attribute in score.perAttribute ? formatAccuracy(score.perAttribute[attribute]) : "–"}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
