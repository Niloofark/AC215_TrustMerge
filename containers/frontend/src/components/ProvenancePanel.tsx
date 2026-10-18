import { useEffect, useRef } from "react";
import { api } from "../api/client";
import {
  formatConfidence,
  formatDateTime,
  formatPercent,
  formatValue,
  isUrl,
  rawIfDifferent,
  shortRecordId,
} from "../utils/format";
import { useApi } from "../utils/hooks";
import { actionLabel } from "../utils/status";
import { LoadError } from "./LoadError";
import { StatusBadge } from "./StatusBadge";

type Props = {
  runId: string;
  cellId: string;
  threshold?: number;
  titleOf: (attribute: string) => string;
  onClose: () => void;
};

/** Side panel explaining where one exported value came from and who decided on it. */
export function ProvenancePanel({ runId, cellId, threshold, titleOf, onClose }: Props) {
  const detail = useApi(() => api.cell(runId, cellId, threshold), [runId, cellId, threshold]);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  // A native modal <dialog> keeps keyboard focus inside and makes the page behind it inert.
  // Focus goes back to the value that opened it when it closes.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal(); // StrictMode runs this effect twice in development
    closeRef.current?.focus();
    return () => opener?.focus();
  }, []);

  const cell = detail.data;
  const raw = cell && rawIfDifferent(cell.attribute, cell.final_value);

  return (
    <dialog
      ref={dialogRef}
      className="drawer"
      aria-labelledby="provenance-title"
      // Escape fires "cancel": let React unmount the panel instead of the browser closing it.
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      // The content fills the dialog, so a click on the dialog element itself is a backdrop click.
      onClick={(event) => event.target === event.currentTarget && onClose()}
    >
      <div className="drawer-inner">
        <header className="drawer-head">
          <h2 id="provenance-title">{cell ? `${cell.entity_name} — ${titleOf(cell.attribute)}` : "Provenance"}</h2>
          <button ref={closeRef} type="button" className="button small" onClick={onClose}>
            Close
          </button>
        </header>

        {detail.error && <LoadError what="this value" message={detail.error} />}
        {cell && (
          <>
            <dl className="facts">
              <div>
                <dt>Status</dt>
                <dd>
                  <StatusBadge status={cell.final_status} />
                </dd>
              </div>
              <div>
                <dt>Exported value</dt>
                <dd>
                  {formatValue(cell.attribute, cell.final_value) || <span className="muted">no value</span>}
                  {raw && <span className="option-raw">{raw}</span>}
                </dd>
              </div>
              <div>
                <dt>Confidence</dt>
                <dd>
                  {formatConfidence(cell.confidence)} <span className="muted">from {cell.confidence_source}</span>
                </dd>
              </div>
            </dl>
            <p className="evidence">{cell.evidence}</p>

            <h3>Candidate values</h3>
            {cell.options.length === 0 && <p className="muted">No source gives a value for this attribute.</p>}
            <ul className="prov-options">
              {cell.options.map((option) => (
                <li key={option.value} className={option.is_selected ? "is-fused" : undefined}>
                  <p className="prov-value">
                    {formatValue(cell.attribute, option.value)}
                    {option.is_selected && <span className="fused-tag">Fused value</span>}
                  </p>
                  <p className="prov-meta">
                    {option.sources.join(", ")}: {option.support} of {cell.n_sources}{" "}
                    {cell.n_sources === 1 ? "source" : "sources"},{" "}
                    {option.score !== null ? `score ${option.score.toFixed(2)}` : `${formatPercent(option.share, 1)} share`}
                  </p>
                  <ul className="record-ids">
                    {option.record_ids.map((id) => (
                      <li key={id}>
                        {isUrl(id) ? (
                          <a href={id} target="_blank" rel="noreferrer" title={id}>
                            {shortRecordId(id)}
                          </a>
                        ) : (
                          <span title={id}>{id}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>

            <h3>Decision history</h3>
            {cell.history.length === 0 ? (
              <p className="muted">No reviewer decisions yet.</p>
            ) : (
              <ol className="history">
                {cell.history.map((decision) => (
                  <li key={decision.decision_id}>
                    <p>
                      <strong>{actionLabel(decision.action)}</strong>
                      {decision.value !== null && <> “{formatValue(cell.attribute, decision.value)}”</>} by{" "}
                      {decision.reviewer}
                    </p>
                    <p className="muted">
                      {formatDateTime(decision.created_at)}, confidence {formatConfidence(decision.confidence)}, was “
                      {formatValue(cell.attribute, decision.previous_value)}”
                    </p>
                    {decision.note && <p className="history-note">{decision.note}</p>}
                  </li>
                ))}
              </ol>
            )}
          </>
        )}
      </div>
    </dialog>
  );
}
