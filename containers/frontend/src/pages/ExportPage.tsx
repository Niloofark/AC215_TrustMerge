import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, decisionLogUrl, exportCsvUrl, type RecordOut } from "../api/client";
import { LoadError } from "../components/LoadError";
import { Pager } from "../components/Pager";
import { ProvenancePanel } from "../components/ProvenancePanel";
import { formatConfidence, formatCount, formatThreshold, formatValue } from "../utils/format";
import { useApi, useAttributeTitles, useDebouncedValue } from "../utils/hooks";
import { defaultProvenanceCell } from "../utils/provenance";
import { useThreshold } from "../utils/routes";
import { STATUS_INFO, type Tone } from "../utils/status";

const PAGE_SIZE = 50;
type Highlight = "all" | Tone;

export function ExportPage() {
  const { runId = "" } = useParams();
  const [threshold] = useThreshold();
  const titleOf = useAttributeTitles();
  const summary = useApi(() => api.summary(runId, threshold), [runId, threshold]);

  const [search, setSearch] = useState("");
  const [highlight, setHighlight] = useState<Highlight>("all");
  const q = useDebouncedValue(search.trim());
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [runId, threshold, q]);
  const records = useApi(
    () => api.records(runId, { threshold, q, offset, limit: PAGE_SIZE }),
    [runId, threshold, q, offset],
  );

  const [selection, setSelection] = useState<{ runId: string; cellId: string }>();
  const run = summary.data;
  const attributes = run?.attributes ?? [];
  const activeThreshold = threshold ?? run?.default_threshold;
  const items = records.data?.items ?? [];
  const defaultCell = defaultProvenanceCell(items, attributes);
  const selectedIsVisible = selection?.runId === runId && items.some((record) =>
    Object.values(record.cells).some((cell) => cell.cell_id === selection.cellId),
  );
  const openCell = selectedIsVisible
    ? items.flatMap((record) => Object.values(record.cells)).find((cell) => cell.cell_id === selection.cellId)
    : defaultCell;
  const openCellId = openCell?.cell_id;

  return (
    <section className="panel export" aria-labelledby="export-title">
      <header className="panel-head">
        <h1 id="export-title" className="visually-hidden">Export consolidated data</h1>
        <p className="head-summary">
          {run
            ? `${formatCount(run.n_entities)} records · ${formatCount(run.n_cells)} values · threshold ${activeThreshold === undefined ? "" : formatThreshold(activeThreshold)}`
            : "Loading consolidated records…"}
        </p>
        {run && <p className="head-method muted">{run.method}</p>}
      </header>
      <div className="panel-body">
        {summary.error && <LoadError what="the run summary" message={summary.error} />}

        <div className="table-tools">
          <p className="label">Consolidated records</p>
          <div className="export-toolbar-controls">
            <label className="field inline-field">
              <span>Company</span>
              <input type="search" placeholder="Search by name" value={search} onChange={(e) => setSearch(e.target.value)} />
            </label>
            <label className="field inline-field">
              <span>Highlight</span>
              <select value={highlight} onChange={(e) => setHighlight(e.target.value as Highlight)} aria-describedby="highlight-help">
                <option value="all">All values</option>
                <option value="review">Needs review</option>
                <option value="reviewer">Reviewer decisions</option>
                <option value="unresolved">{STATUS_INFO.unresolved.label}</option>
                <option value="auto">Auto-accepted</option>
              </select>
            </label>
            <span id="highlight-help" className="visually-hidden">Emphasize a status without hiding records.</span>
          </div>
        </div>

        <p className="export-legend muted">
          Plain: auto-accepted · amber, dashed: needs review · indigo ✓ ✎ ✕: reviewer decision · italic "no value": no source gives one, or a reviewer marked it unresolved (✕). Click a value to see its sources.
        </p>

        {records.error && <LoadError what="the records" message={records.error} />}
        <div className="table-wrap records-wrap">
          <table className="records" aria-busy={records.loading}>
            <caption className="visually-hidden">Consolidated records. Select a value to inspect its provenance below.</caption>
            <thead>
              <tr>
                {attributes.map((attribute) => (
                  <th key={attribute} scope="col">{titleOf(attribute)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((record) => (
                <RecordRow
                  key={record.entity_key}
                  record={record}
                  attributes={attributes}
                  highlight={highlight}
                  selectedCellId={openCellId}
                  onOpen={(cellId) => setSelection({ runId, cellId })}
                />
              ))}
            </tbody>
          </table>
          {records.loading && !records.data && <p className="table-empty" role="status">Loading records…</p>}
          {records.data?.total === 0 && (
            <p className="table-empty">{q ? `No companies match “${q}”.` : "This run has no records."}</p>
          )}
        </div>
        {records.data && (
          <Pager offset={offset} limit={PAGE_SIZE} total={records.data.total} onChange={setOffset} />
        )}

        <div className="export-bottom">
          {openCellId ? (
            <ProvenancePanel key={`${runId}:${openCellId}`} runId={runId} cellId={openCellId} confidence={openCell?.confidence ?? null} threshold={threshold} titleOf={titleOf} />
          ) : (
            <section className="provenance" aria-labelledby="provenance-title">
              <h2 id="provenance-title">Value provenance</h2>
              <p className="muted">Select a value to see its sources and decision history.</p>
            </section>
          )}
          <div className="downloads">
            {run && (
              <p className="export-pending">
                {run.counts.pending_review > 0
                  ? `${formatCount(run.counts.pending_review)} values still need review. They export with status needs_review.`
                  : "No values are waiting for review."}
              </p>
            )}
            <a className="button primary block" href={exportCsvUrl(runId, activeThreshold)} download>
              Download CSV with provenance
            </a>
            <a className="button block" href={decisionLogUrl(runId)} download>
              Download decision log
            </a>
            <p className="hint">
              {activeThreshold === undefined
                ? "One row per company: each attribute's value, status, confidence and source records."
                : `One row per company: each attribute's value, status, confidence and source records, at threshold ${formatThreshold(activeThreshold)}.`}{" "}
              (In the CSV, status unresolved means no source gives a value.) A reviewer&rsquo;s Mark unresolved exports as reviewer_unresolved.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}

type RowProps = { record: RecordOut; attributes: string[]; highlight: Highlight; selectedCellId?: string; onOpen: (cellId: string) => void };

function RecordRow({ record, attributes, highlight, selectedCellId, onOpen }: RowProps) {
  return (
    <tr>
      {attributes.map((attribute) => {
        const cell = record.cells[attribute];
        if (!cell) return <td key={attribute} />;
        const info = STATUS_INFO[cell.status];
        const display = formatValue(attribute, cell.value);
        const dimmed = attribute !== "name" && highlight !== "all" && info.tone !== highlight;
        const Cell = attribute === "name" ? "th" : "td";
        return (
          <Cell key={attribute} scope={attribute === "name" ? "row" : undefined}>
            <button
              type="button"
              className={`value tone-${info.tone}${dimmed ? " is-dimmed" : ""}${selectedCellId === cell.cell_id ? " is-selected" : ""}`}
              aria-pressed={selectedCellId === cell.cell_id}
              aria-controls="provenance-panel"
              title={`${display || "No value"}\n${info.label}, confidence ${formatConfidence(cell.confidence)}`}
              onClick={() => onOpen(cell.cell_id)}
            >
              {info.mark && <span aria-hidden="true">{info.mark}</span>}
              {display || <span className="value-empty">no value</span>}
              <span className="visually-hidden">, {info.label}</span>
            </button>
          </Cell>
        );
      })}
    </tr>
  );
}
