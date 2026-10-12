import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, decisionLogUrl, exportCsvUrl, type RecordOut } from "../api/client";
import { LoadError } from "../components/LoadError";
import { Pager } from "../components/Pager";
import { ProvenancePanel } from "../components/ProvenancePanel";
import { StatusBadge } from "../components/StatusBadge";
import { formatConfidence, formatValue } from "../utils/format";
import { useApi, useAttributeTitles, useDebouncedValue } from "../utils/hooks";
import { useThreshold } from "../utils/routes";
import { STATUS_INFO, STATUS_ORDER } from "../utils/status";

const PAGE_SIZE = 50;

export function ExportPage() {
  const { runId = "" } = useParams();
  const [threshold] = useThreshold();
  const titleOf = useAttributeTitles();
  const summary = useApi(() => api.summary(runId, threshold), [runId, threshold]);

  const [search, setSearch] = useState("");
  const q = useDebouncedValue(search.trim());
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [runId, threshold, q]);
  const records = useApi(
    () => api.records(runId, { threshold, q, offset, limit: PAGE_SIZE }),
    [runId, threshold, q, offset],
  );

  const [openCellId, setOpenCellId] = useState<string>();
  const run = summary.data;
  const attributes = run?.attributes ?? [];
  const activeThreshold = threshold ?? run?.threshold;

  return (
    <div className="export">
      <header className="page-head with-actions">
        <div>
          <h1>Export</h1>
          {run && (
            <p className="page-sub">
              {run.method}, auto-accept threshold {activeThreshold?.toFixed(2)}. Click a value to see its provenance.
            </p>
          )}
        </div>
        <div className="actions">
          <a className="button primary" href={exportCsvUrl(runId, activeThreshold)} download>
            Download CSV with provenance
          </a>
          <a className="button" href={decisionLogUrl(runId)} download>
            Download decision log (JSONL)
          </a>
        </div>
      </header>

      {summary.error && <LoadError what="the run summary" message={summary.error} />}

      <div className="table-tools">
        <label className="field">
          <span>Company</span>
          <input type="search" placeholder="Search by name" value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
        <ul className="legend" aria-label="Status legend">
          {STATUS_ORDER.map((status) => (
            <li key={status}>
              <StatusBadge status={status} />
            </li>
          ))}
        </ul>
      </div>

      {records.error && <LoadError what="the records" message={records.error} />}
      <div className="table-wrap">
        <table className="records" aria-busy={records.loading}>
          <thead>
            <tr>
              {attributes.map((attribute) => (
                <th key={attribute} scope="col">
                  {titleOf(attribute)}
                </th>
              ))}
              <th scope="col">Sources</th>
            </tr>
          </thead>
          <tbody>
            {records.data?.items.map((record) => (
              <RecordRow key={record.entity_key} record={record} attributes={attributes} onOpen={setOpenCellId} />
            ))}
          </tbody>
        </table>
        {records.data?.total === 0 && (
          <p className="table-empty">{q ? `No companies match “${q}”.` : "This run has no records."}</p>
        )}
      </div>
      {records.data && (
        <Pager offset={offset} limit={PAGE_SIZE} total={records.data.total} onChange={setOffset} />
      )}

      {openCellId && (
        <ProvenancePanel
          runId={runId}
          cellId={openCellId}
          threshold={threshold}
          titleOf={titleOf}
          onClose={() => setOpenCellId(undefined)}
        />
      )}
    </div>
  );
}

type RowProps = { record: RecordOut; attributes: string[]; onOpen: (cellId: string) => void };

function RecordRow({ record, attributes, onOpen }: RowProps) {
  return (
    <tr>
      {attributes.map((attribute) => {
        const cell = record.cells[attribute];
        if (!cell) return <td key={attribute} />;
        const info = STATUS_INFO[cell.status];
        const display = formatValue(attribute, cell.value);
        const Cell = attribute === "name" ? "th" : "td";
        return (
          <Cell key={attribute} scope={attribute === "name" ? "row" : undefined}>
            <button
              type="button"
              className={`value tone-${info.tone}`}
              title={`${cell.value || "No value"}\n${info.label}, confidence ${formatConfidence(cell.confidence)}`}
              onClick={() => onOpen(cell.cell_id)}
            >
              {info.mark && <span aria-hidden="true">{info.mark}</span>}
              {display || <span className="value-empty">no value</span>}
              <span className="visually-hidden">, {info.label}</span>
            </button>
          </Cell>
        );
      })}
      <td className="record-sources">{record.sources.join(", ")}</td>
    </tr>
  );
}
