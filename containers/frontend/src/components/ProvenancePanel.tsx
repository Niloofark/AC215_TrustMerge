import { api, type Cell, type Option } from "../api/client";
import {
  formatConfidence,
  formatDateTime,
  formatPercent,
  formatValue,
  isUrl,
  rawIfDifferent,
  shortRecordId,
} from "../utils/format";
import { agreeingSources, broadLabelNote, isBroadLabel, isCombined, isMixed, mixedNote } from "../utils/options";
import { useApi } from "../utils/hooks";
import { actionLabel, fusionDecisionLabel, STATUS_INFO } from "../utils/status";
import { LoadError } from "./LoadError";

type Props = {
  runId: string;
  cellId: string;
  confidence: number | null;
  threshold?: number;
  titleOf: (attribute: string) => string;
};

/** "dbpedia, forbes: 1 of 2 sources, score 0.60": who gives the value, how many agree, then the score or share. */
function sourceLine(cell: Cell, option: Option): string {
  const agreement = isMixed(cell.attribute, option)
    ? mixedNote(option, cell.n_sources)
    : `${agreeingSources(option)} of ${cell.n_sources} ${cell.n_sources === 1 ? "source" : "sources"}`;
  const strength =
    option.score !== null
      ? `score ${option.score.toFixed(2)}`
      : `${formatPercent(agreeingSources(option), cell.n_sources)} source share`;
  return `${option.sources.join(", ")}: ${agreement}, ${strength}`;
}

/** Inline summary with the complete source evidence and decision history on demand. */
export function ProvenancePanel({ runId, cellId, confidence, threshold, titleOf }: Props) {
  const detail = useApi(() => api.cell(runId, cellId, threshold), [runId, cellId, threshold]);
  const cell = detail.data;
  const raw = cell && rawIfDifferent(cell.attribute, cell.final_value);

  return (
    <section
      id="provenance-panel"
      className="provenance"
      aria-labelledby="provenance-title"
      aria-busy={detail.loading}
    >
      <div className="provenance-summary" aria-live="polite">
        <h2 id="provenance-title">
          {cell ? `Provenance for “${cell.entity_name} · ${titleOf(cell.attribute)}”` : "Value provenance"}
        </h2>
        {detail.loading && !cell && <p className="muted">Loading provenance…</p>}
        {cell && (
          <>
            <p className="provenance-pair">
              <span>Selected: {formatValue(cell.attribute, cell.final_value) || "none"}</span>
              <span>Confidence: {formatConfidence(confidence)}</span>
            </p>
            <p>Sources: {cell.final_sources.length ? cell.final_sources.join(", ") : cell.final_status === "reviewer_edited" ? "none (reviewer-provided value)" : "none"}</p>
            <p>
              Decision: {STATUS_INFO[cell.final_status].label.toLowerCase()}
              {cell.decision && ` by ${cell.decision.reviewer}`}
            </p>
          </>
        )}
      </div>
      {detail.error && <LoadError what="this value" message={detail.error} />}
      {cell && (
        <details className="provenance-details">
          <summary>Evidence and decision history</summary>
          <div className="provenance-detail-body">
            {raw && <p>Full value: {raw}</p>}
            <p className="muted">Original fused value confidence: {formatConfidence(cell.confidence)}, from {cell.confidence_source}.</p>
            <p>{cell.evidence}</p>

            <h3>Candidate values</h3>
            {cell.options.length === 0 && <p className="muted">No source gives a value for this attribute.</p>}
            <ul className="prov-options">
              {cell.options.map((option) => (
                <li key={option.value} className={option.is_selected ? "is-fused" : undefined}>
                  <p className="prov-value">
                    {formatValue(cell.attribute, option.value)}
                    {option.is_selected && <span className="fused-tag">Fusion&apos;s pick</span>}
                  </p>
                  <p className="prov-meta">
                    {isCombined(cell.attribute, option) ? (
                      <>Combines {option.sources.join(", ")}; no source gives this list whole.</>
                    ) : isBroadLabel(cell.attribute, option) ? (
                      <>{broadLabelNote(option.sources)}.</>
                    ) : (
                      sourceLine(cell, option)
                    )}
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
                      {formatDateTime(decision.created_at)}, {fusionDecisionLabel(decision.fusion_decision)}, was “
                      {formatValue(cell.attribute, decision.previous_value)}”
                    </p>
                    {decision.note && <p className="history-note">{decision.note}</p>}
                  </li>
                ))}
              </ol>
            )}
          </div>
        </details>
      )}
    </section>
  );
}
