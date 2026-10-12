import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Cell, DecisionIn } from "../api/client";
import { formatConfidence, formatPercent, formatValue, rawIfDifferent, shortRecordId } from "../utils/format";
import { useShortcuts } from "../utils/hooks";
import { SourceLanes, sourcesWithValue } from "./SourceLanes";

export type Decision = { action: DecisionIn["action"]; value: string | null; note: string };

type Props = {
  cell: Cell;
  attributeTitle: string;
  sourceOrder: string[];
  threshold: number;
  saving: boolean;
  onDecide: (decision: Decision) => void;
};

/**
 * The detail pane for one value in the queue: the candidate values with their
 * sources, the evidence, and the three decisions. The parent renders it with
 * key={cell.cell_id}, so the choice, edit and note reset for every new cell.
 */
export function CellReview({ cell, attributeTitle, sourceOrder, threshold, saving, onDecide }: Props) {
  const fusedOption = cell.options.find((option) => option.is_selected);
  const [chosen, setChosen] = useState(fusedOption?.value ?? cell.fused_value);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const present = sourcesWithValue(cell.options);

  // Accept needs a value; with nothing fused and no option chosen the reviewer must pick or edit.
  const canAccept = chosen.trim() !== "";
  const accept = () => canAccept && onDecide({ action: "accept", value: chosen, note });
  const markUnresolved = () => onDecide({ action: "unresolved", value: null, note });
  const startEdit = () => {
    setDraft(chosen);
    setEditing(true);
  };
  const saveEdit = (event: FormEvent) => {
    event.preventDefault();
    if (draft.trim()) onDecide({ action: "edit", value: draft.trim(), note });
  };

  const shortcuts: Record<string, () => void> = { a: accept, e: startEdit, u: markUnresolved };
  cell.options.slice(0, 9).forEach((option, index) => {
    shortcuts[String(index + 1)] = () => setChosen(option.value);
  });
  useShortcuts(shortcuts, !saving && !editing);

  // A new cell replaces the buttons the reviewer just clicked; put focus on its heading
  // instead of letting it fall back to the page, so keyboard users stay in the pane.
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (document.activeElement === document.body) titleRef.current?.focus({ preventScroll: true });
  }, []);

  return (
    <article className="sheet" aria-labelledby="cell-title">
      <header className="sheet-head">
        <h2 id="cell-title" ref={titleRef} tabIndex={-1}>
          {cell.entity_name} — {attributeTitle}
        </h2>
        <dl className="facts">
          <div>
            <dt>Confidence</dt>
            <dd>
              {formatConfidence(cell.confidence)} <span className="muted">below {threshold.toFixed(2)}</span>
            </dd>
          </div>
          <div>
            <dt>Sources with a value</dt>
            <dd>
              {cell.n_sources} of {sourceOrder.length}
            </dd>
          </div>
          <div>
            <dt>Matched cluster</dt>
            <dd title={cell.cluster_id}>{shortRecordId(cell.cluster_id)}</dd>
          </div>
        </dl>
      </header>

      <fieldset className="options" disabled={saving}>
        <legend>Candidate values</legend>
        {cell.options.length === 0 && <p className="muted">No source gives a value for this attribute.</p>}
        {cell.options.map((option, index) => {
          const raw = rawIfDifferent(cell.attribute, option.value);
          const isChosen = option.value === chosen;
          return (
            <label key={option.value} className={`option${isChosen ? " is-chosen" : ""}`}>
              <input
                type="radio"
                name={`option-${cell.cell_id}`}
                checked={isChosen}
                onChange={() => setChosen(option.value)}
              />
              <kbd className="option-key" aria-hidden="true">
                {index + 1}
              </kbd>
              <span className="option-body">
                <span className="option-value">
                  {formatValue(cell.attribute, option.value) || <span className="muted">empty</span>}
                  {raw && <span className="option-raw">{raw}</span>}
                </span>
                <span className="option-meta">
                  <SourceLanes order={sourceOrder} backing={option.sources} present={present} />
                  <span>{option.sources.join(", ")}</span>
                  <span>
                    {option.support} of {cell.n_sources} {cell.n_sources === 1 ? "source" : "sources"}
                  </span>
                  <span>
                    {option.score !== null ? `score ${option.score.toFixed(2)}` : `${formatPercent(option.share, 1)} share`}
                  </span>
                  {option.is_selected && <span className="fused-tag">Fused value</span>}
                </span>
              </span>
            </label>
          );
        })}
      </fieldset>

      <p className="evidence">{cell.evidence}</p>

      <label className="field">
        <span>Note (optional)</span>
        <input value={note} maxLength={2000} onChange={(event) => setNote(event.target.value)} disabled={saving} />
      </label>

      {editing ? (
        <form className="edit-form" onSubmit={saveEdit}>
          <label className="field">
            <span>Corrected value</span>
            <input
              autoFocus
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => event.key === "Escape" && setEditing(false)}
            />
          </label>
          <div className="actions">
            <button type="submit" className="button pen" disabled={saving || !draft.trim()}>
              Save edit
            </button>
            <button type="button" className="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="actions">
          <button type="button" className="button pen" onClick={accept} disabled={saving || !canAccept}>
            Accept <kbd>a</kbd>
          </button>
          <button type="button" className="button" onClick={startEdit} disabled={saving}>
            Edit <kbd>e</kbd>
          </button>
          <button type="button" className="button" onClick={markUnresolved} disabled={saving}>
            Mark unresolved <kbd>u</kbd>
          </button>
        </div>
      )}
    </article>
  );
}
