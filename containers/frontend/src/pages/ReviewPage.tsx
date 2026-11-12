import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { CellReview, type Decision } from "../components/CellReview";
import { LoadError } from "../components/LoadError";
import { Pager } from "../components/Pager";
import { TriageBar } from "../components/TriageBar";
import { formatConfidence, formatCount, formatValue, formatThreshold } from "../utils/format";
import { useApi, useAttributeTitles, useDebouncedValue, useShortcuts } from "../utils/hooks";
import { clampIndex, lastPageOffset } from "../utils/queue";
import { nameConflict } from "../utils/review";
import { loadReviewer, saveReviewer } from "../utils/reviewer";
import { loadShortcuts, saveShortcuts } from "../utils/shortcuts";
import { WHAT_IF_HINT, thresholdHint } from "../utils/thresholdHint";
import {
  THRESHOLD_DEBOUNCE_MS,
  THRESHOLD_MAX,
  THRESHOLD_MIN,
  THRESHOLD_STEP,
  runPagePath,
  useThreshold,
} from "../utils/routes";
import { actionLabel } from "../utils/status";

const PAGE_SIZE = 50;

export function ReviewPage() {
  const { runId = "" } = useParams();
  const [threshold, setThreshold, resetThreshold] = useThreshold();
  const titleOf = useAttributeTitles();
  // The slider and its output follow `threshold` at once. The requests wait until the slider has rested: a drag crosses
  // up to 50 steps in a second, and each would send two requests (the summary and the queue), which the app's rate
  // limit refuses (HTTP 429). A response to an older request is ignored by useApi, so a slow one cannot overwrite the
  // answer for the value the slider stopped on.
  const requestedThreshold = useDebouncedValue(threshold, THRESHOLD_DEBOUNCE_MS);
  const summary = useApi(() => api.summary(runId, requestedThreshold), [runId, requestedThreshold]);

  // Queue filters and position.
  const [attribute, setAttribute] = useState("");
  const [search, setSearch] = useState("");
  const q = useDebouncedValue(search.trim());
  const [offset, setOffset] = useState(0);
  const [index, setIndex] = useState(0);
  const queue = useApi(
    () =>
      api.cells(runId, {
        status: "needs_review",
        reviewed: false,
        threshold: requestedThreshold,
        attribute,
        q,
        offset,
        limit: PAGE_SIZE,
      }),
    [runId, requestedThreshold, attribute, q, offset],
  );

  useEffect(() => {
    setOffset(0);
    setIndex(0);
  }, [runId, requestedThreshold, attribute, q]);

  // Cells decided in this session are hidden at once, before the queue reloads.
  const [decided, setDecided] = useState<Set<string>>(new Set());
  const items = (queue.data?.items ?? []).filter((cell) => !decided.has(cell.cell_id));
  const position = clampIndex(index, items.length);
  const current = items[position];

  // When the last cells of the last page are decided, go to the page that still has items.
  // Only act on a response for the current offset, so a stale empty page cannot step back twice.
  useEffect(() => {
    const page = queue.data;
    if (!page || page.items.length > 0 || page.offset !== offset) return;
    const target = lastPageOffset(page.total, PAGE_SIZE);
    if (offset > target) setOffset(target);
  }, [queue.data, offset]);

  const selectedRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [current?.cell_id]);

  const [reviewer, setReviewer] = useState(loadReviewer);
  const [saving, setSaving] = useState(false);
  // Off by default: a stray key would record a decision in the shared log, which has no undo.
  const [shortcutsOn, setShortcutsOn] = useState(loadShortcuts);
  // While a decision saves or the queue reloads, the list is about to change under the
  // reviewer, so moving and deciding wait until it settles.
  const busy = saving || queue.loading;

  useShortcuts(
    {
      j: () => setIndex(clampIndex(position + 1, items.length)),
      k: () => setIndex(clampIndex(position - 1, items.length)),
    },
    shortcutsOn && !busy,
  );
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string }>();

  async function decide({ action, value, note }: Decision) {
    if (!current) return;
    const where = `${current.entity_name} — ${titleOf(current.attribute)}`;
    setSaving(true);
    try {
      await api.decide(runId, {
        cell_id: current.cell_id,
        action,
        value,
        reviewer: reviewer.trim() || "anonymous",
        note: note.trim() || null,
      });
      setDecided((previous) => new Set(previous).add(current.cell_id));
      setMessage({
        kind: "ok",
        text:
          value === null
            ? `${actionLabel(action)}: ${where}`
            : `${actionLabel(action)} “${formatValue(current.attribute, value)}” for ${where}`,
      });
      queue.reload();
      summary.reload();
    } catch (error) {
      setMessage({ kind: "error", text: `Not saved: ${error instanceof Error ? error.message : String(error)}` });
    } finally {
      setSaving(false);
    }
  }

  const run = summary.data;
  // Undefined until the summary arrives, so nothing shows a threshold the run does not use.
  const activeThreshold = threshold ?? run?.default_threshold;
  // What the queue and the summary on screen were fetched for: the cards and messages name this one, not the slider's
  // value, which is ahead of them while the debounce settles.
  const settledThreshold = requestedThreshold ?? run?.default_threshold;
  const sourceOrder = run?.sources.map((source) => source.name) ?? [];
  const filtered = attribute !== "" || q !== "";

  return (
    <section className="review panel" aria-labelledby="review-title">
      <header className="panel-head">
        <h1 id="review-title" className="visually-hidden">Review uncertain cases</h1>
        <p className="head-summary">{run
          ? `${formatCount(run.counts.pending_review)} ${run.counts.pending_review === 1 ? "value" : "values"} left to review · ${formatCount(run.counts.reviewed)} reviewed so far`
          : "Review uncertain cases"}</p>
        {run && <p className="head-method muted">{run.method}</p>}
      </header>
      <div className="panel-body">
        {summary.loading && !run && <p className="notice" role="status">Loading the review queue…</p>}

        {summary.error && <LoadError what="the run summary" message={summary.error} />}
        {run && (
          <section className="statsbar" aria-label="Review status">
            <TriageBar counts={run.counts} />
            <div className="threshold-panel">
              <div className="threshold">
                <label htmlFor="threshold">Auto-accept threshold</label>
                <input
                  id="threshold"
                  type="range"
                  min={THRESHOLD_MIN}
                  max={THRESHOLD_MAX}
                  step={THRESHOLD_STEP}
                  // The browser places the thumb on the nearest 0.01 step (0.957 shows at 0.96); the output and the
                  // counts use the exact value.
                  value={activeThreshold ?? run.default_threshold}
                  onChange={(event) => setThreshold(Number(event.target.value))}
                  title="Values at or above this confidence are accepted without review."
                />
                <output htmlFor="threshold">{formatThreshold(activeThreshold ?? run.default_threshold)}</output>
                {threshold !== undefined && threshold !== run.default_threshold && (
                  <button type="button" className="button small" onClick={resetThreshold}>
                    {`Reset to ${formatThreshold(run.default_threshold)}`}
                  </button>
                )}
              </div>
              <p className="hint">{thresholdHint(run)}</p>
              <p className="hint">{WHAT_IF_HINT}</p>
            </div>
          </section>
        )}

        <div className="review-body">
          <section className="queue" aria-labelledby="queue-title">
            <h2 id="queue-title" className="label">Queue</h2>
            <p className="hint">Lowest confidence first. Many of these are wrong matches or source errors: check the record names under each value.</p>
            <div className="queue-filters">
              <label className="field">
                <span className="visually-hidden">Attribute</span>
                <select value={attribute} onChange={(event) => setAttribute(event.target.value)}>
                  <option value="">All attributes</option>
                  {run?.per_attribute.map((counts) => (
                    <option key={counts.attribute} value={counts.attribute}>
                      {titleOf(counts.attribute)} ({counts.pending_review})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="visually-hidden">Company</span>
                <input
                  type="search"
                  placeholder="Search company"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
            </div>

            {queue.error && <LoadError what="the review queue" message={queue.error} />}
            <ol className="queue-list" aria-busy={queue.loading}>
              {items.map((cell, i) => {
                const selected = cell === current;
                const { possibleWrongMatch, nameCount } = nameConflict(cell);
                return (
                  <li key={cell.cell_id}>
                    <button
                      type="button"
                      ref={selected ? selectedRef : undefined}
                      className={`queue-item${selected ? " is-selected" : ""}${possibleWrongMatch ? " is-conflicting" : ""}`}
                      aria-current={selected}
                      onClick={() => setIndex(i)}
                    >
                      <span className="qi-entity">{cell.entity_name}</span>
                      <span className="qi-confidence" title="Confidence">
                        {`conf. ${formatConfidence(cell.confidence)}`}
                      </span>
                      <span className="qi-detail">
                        {possibleWrongMatch
                          ? `Possible wrong match · ${nameCount} names`
                          : `${titleOf(cell.attribute)} · ${cell.options.length > 1 ? `${cell.options.length} values` : cell.n_sources === 1 ? "one source only" : `${cell.n_sources} sources`}`}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
            {queue.data && (
              <Pager
                offset={offset}
                limit={PAGE_SIZE}
                total={queue.data.total}
                onChange={(next) => {
                  setOffset(next);
                  setIndex(0);
                }}
              />
            )}
          </section>

          <section className="detail" aria-label="Selected value">
            {/* Always rendered, so screen readers announce the first message too. */}
            <p
              className={message ? `notice ${message.kind === "ok" ? "notice-ok" : "notice-error"}` : "visually-hidden"}
              role="status"
            >
              {message?.text}
            </p>
            {current ? (
              <CellReview
                key={current.cell_id}
                cell={current}
                attributeTitle={titleOf(current.attribute)}
                sourceOrder={sourceOrder}
                threshold={settledThreshold}
                saving={busy}
                shortcuts={shortcutsOn}
                onDecide={decide}
              />
            ) : (
              queue.data && (
                <div className="sheet empty">
                  {filtered ? (
                    <p>No values match these filters. Clear the search or pick another attribute.</p>
                  ) : (
                    <p>
                      Nothing is waiting for review
                      {settledThreshold === undefined ? "" : ` at threshold ${formatThreshold(settledThreshold)}`}.{" "}
                      <Link to={runPagePath(runId, "export", threshold)}>Export the records</Link>, or raise the threshold
                      to review more values.
                    </p>
                  )}
                </div>
              )
            )}
          </section>
        </div>
        <footer className="review-foot">
          <p>Each decision is saved immediately to the shared decision log with your name, the value it replaces and what the pipeline had decided. It can't be undone here.</p>
          <label className="field reviewer">
            <span>Reviewer</span>
            <input
              value={reviewer}
              placeholder="Your name"
              autoComplete="name"
              maxLength={100}
              onChange={(event) => {
                setReviewer(event.target.value);
                saveReviewer(event.target.value);
              }}
            />
          </label>
          <details className="shortcuts">
            <summary>Keyboard shortcuts</summary>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={shortcutsOn}
                onChange={(event) => {
                  setShortcutsOn(event.target.checked);
                  saveShortcuts(event.target.checked);
                }}
              />
              <span>Use keyboard shortcuts</span>
            </label>
            <p>
              Keys: <kbd>j</kbd> <kbd>k</kbd> move, <kbd>1</kbd>–<kbd>9</kbd> choose a value, <kbd>0</kbd> choose None supported, <kbd>a</kbd> accept,{" "}
              <kbd>e</kbd> edit, <kbd>u</kbd> mark unresolved.
            </p>
          </details>
        </footer>
      </div>
    </section>
  );
}
