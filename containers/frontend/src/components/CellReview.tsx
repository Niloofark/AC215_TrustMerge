import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Cell } from "../api/client";
import { formatConfidence, formatValue, rawIfDifferent, shortRecordId, formatThreshold } from "../utils/format";
import { useShortcuts } from "../utils/hooks";
import { optionBacking } from "../utils/options";
import { acceptanceDecision, nameConflict, type Decision } from "../utils/review";

export type { Decision } from "../utils/review";

type Props = {
  cell: Cell;
  attributeTitle: string;
  sourceOrder: string[];
  /** Undefined until the run summary arrives; the sentence about it is left out until then. */
  threshold?: number;
  saving: boolean;
  /** Single-key shortcuts act at once on a shared log, so they are off unless the reviewer turned them on. */
  shortcuts?: boolean;
  onDecide: (decision: Decision) => void;
};

/** Candidate selection stays connected to the API's accept, edit and unresolved decisions. */
export function CellReview({ cell, attributeTitle, sourceOrder, threshold, saving, shortcuts: shortcutsOn = false, onDecide }: Props) {
  const fusedOption = cell.options.find((option) => option.is_selected);
  // null is the explicit "None supported" choice; it cannot collide with a source value.
  const [chosen, setChosen] = useState<string | null>(fusedOption?.value ?? cell.fused_value);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [warningDismissed, setWarningDismissed] = useState(false);
  const { possibleWrongMatch, nameCount } = nameConflict(cell);
  const acceptedDecision = acceptanceDecision(chosen, note);
  const canAccept = acceptedDecision !== null;
  const markUnresolved = () => onDecide({ action: "unresolved", value: null, note });
  const accept = () => {
    if (acceptedDecision) onDecide(acceptedDecision);
  };
  const startEdit = () => {
    setDraft(chosen ?? "");
    setEditing(true);
  };
  const saveEdit = (event: FormEvent) => {
    event.preventDefault();
    if (draft.trim() && !saving) onDecide({ action: "edit", value: draft.trim(), note });
  };

  const keys: Record<string, () => void> = { a: accept, e: startEdit, u: markUnresolved, "0": () => setChosen(null) };
  cell.options.slice(0, 9).forEach((option, index) => {
    keys[String(index + 1)] = () => setChosen(option.value);
  });
  useShortcuts(keys, shortcutsOn && !saving && !editing);

  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (document.activeElement === document.body) titleRef.current?.focus({ preventScroll: true });
  }, []);

  return (
    <article className="sheet" aria-labelledby="cell-title">
      <h2 id="cell-title" ref={titleRef} tabIndex={-1}>
        {cell.entity_name} — {attributeTitle}
      </h2>
      {possibleWrongMatch && !warningDismissed && (
        <div className="match-notice" role="note">
          <p><strong>Possible wrong match.</strong> The sources give {nameCount} different names, so these records may not be the same company.</p>
          <p id="match-dismiss-help">Dismissing this warning is temporary and does not confirm or change the matched records.</p>
          <div className="actions">
            <button type="button" className="button small" aria-describedby="match-dismiss-help" onClick={() => setWarningDismissed(true)} disabled={saving}>Dismiss warning for now</button>
          </div>
        </div>
      )}
      <fieldset className="options" disabled={saving}>
        <legend className="visually-hidden">Candidate values</legend>
        <div className="candidate-head" aria-hidden="true"><span>Candidate values</span><span>sources giving it</span></div>
        {cell.options.length === 0 && <p className="muted">No source gives a value for this attribute.</p>}
        {cell.options.map((option, index) => {
          const raw = rawIfDifferent(cell.attribute, option.value);
          const backing = optionBacking(cell.attribute, option, cell.n_sources);
          return (
            <label key={option.value} className={`option${option.value === chosen ? " is-chosen" : ""}`}>
              <input
                className="visually-hidden"
                type="radio"
                name={`option-${cell.cell_id}`}
                aria-keyshortcuts={shortcutsOn && index < 9 ? String(index + 1) : undefined}
                checked={option.value === chosen}
                onChange={() => setChosen(option.value)}
              />
              <span className="option-body">
                <span className="option-value">
                  {shortcutsOn && index < 9 && <><kbd className="option-key" aria-hidden="true">{index + 1}</kbd>{" "}</>}
                  {formatValue(cell.attribute, option.value) || "empty"}
                </span>
                {raw && <span className="option-raw">{raw}</span>}
                <span className="option-meta">{backing.label}{option.is_selected && " · fusion's pick"}</span>
                <span className="option-ids" title={option.record_ids.join("\n")}>
                  {option.record_ids.slice(0, 2).map(shortRecordId).join(", ")}
                  {option.record_ids.length > 2 && ` +${option.record_ids.length - 2}`}
                </span>
              </span>
              <span className="option-score" title={backing.note ?? undefined}>
                {backing.count ?? "–"}
              </span>
            </label>
          );
        })}
        <label className={`option${chosen === null ? " is-chosen" : ""}`}>
          <input className="visually-hidden" type="radio" name={`option-${cell.cell_id}`} aria-keyshortcuts={shortcutsOn ? "0" : undefined} checked={chosen === null} onChange={() => setChosen(null)} />
          <span className="option-value">{shortcutsOn && <><kbd className="option-key" aria-hidden="true">0</kbd>{" "}</>}None supported</span>
          <span className="option-score">–</span>
        </label>
      </fieldset>

      <div className="evidence">
        <span className="muted">Evidence</span>
        <p>{cell.evidence}</p>
        <p>{`${cell.n_sources} of ${sourceOrder.length} ${sourceOrder.length === 1 ? "source" : "sources"} ${cell.n_sources === 1 ? "provides" : "provide"} a value.`}</p>
        {threshold !== undefined && (
          <p>Confidence {formatConfidence(cell.confidence)} is below the auto-accept threshold {formatThreshold(threshold)}.</p>
        )}
      </div>

      <details className="review-notes">
        <summary>Note and record details</summary>
        <div className="review-notes-body">
          <p className="hint">Confidence is based on {cell.confidence_source === "agreement" ? "source agreement" : "model scores"}. Matched cluster: {shortRecordId(cell.cluster_id)}.</p>
          <label className="field">
            <span>Note (optional)</span>
            <input value={note} maxLength={2000} onChange={(event) => setNote(event.target.value)} disabled={saving} />
          </label>
        </div>
      </details>

      {editing ? (
        <form className="edit-form" onSubmit={saveEdit}>
          <label className="field">
            <span className="visually-hidden">Corrected value</span>
            <input autoFocus placeholder="Corrected value" value={draft} disabled={saving}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => event.key === "Escape" && !saving && setEditing(false)} />
          </label>
          <button type="submit" className="button primary" disabled={saving || !draft.trim()}>Save edit</button>
          <button type="button" className="button" onClick={() => setEditing(false)} disabled={saving}>Cancel</button>
        </form>
      ) : (
        <>
          <p className="hint">Accept saves the highlighted value. Edit lets you type a correction. Mark unresolved records that no candidate is right. Each saves at once and opens the next value.</p>
          <div className="decision-actions">
            <button type="button" className="button primary" onClick={accept} disabled={saving || !canAccept} title={shortcutsOn ? "Accept (a)" : undefined}>Accept</button>
            <button type="button" className="button" onClick={startEdit} disabled={saving} title={shortcutsOn ? "Edit (e)" : undefined}>Edit</button>
            <button type="button" className="button" onClick={markUnresolved} disabled={saving} title={shortcutsOn ? "Mark unresolved (u)" : undefined}>Mark unresolved</button>
          </div>
        </>
      )}
    </article>
  );
}
