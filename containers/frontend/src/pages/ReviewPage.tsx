import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { CellReview, type Decision } from "../components/CellReview";
import { LoadError } from "../components/LoadError";
import { Pager } from "../components/Pager";
import { SourceLanes, fusedSources, sourcesWithValue } from "../components/SourceLanes";
import { TriageBar } from "../components/TriageBar";
import { formatConfidence, formatValue } from "../utils/format";
import { useApi, useAttributeTitles, useDebouncedValue, useShortcuts } from "../utils/hooks";
import { clampIndex, lastPageOffset } from "../utils/queue";
import { loadReviewer, saveReviewer } from "../utils/reviewer";
import { THRESHOLD_MAX, THRESHOLD_MIN, THRESHOLD_STEP, runPagePath, useThreshold } from "../utils/routes";
import { actionLabel } from "../utils/status";

const PAGE_SIZE = 50;

export function ReviewPage() {
  const { runId = "" } = useParams();
  const [threshold, setThreshold] = useThreshold();
  const titleOf = useAttributeTitles();
  const summary = useApi(() => api.summary(runId, threshold), [runId, threshold]);

  // Queue filters and position.
  const [attribute, setAttribute] = useState("");
  const [search, setSearch] = useState("");
  const q = useDebouncedValue(search.trim());
  const [offset, setOffset] = useState(0);
  const [index, setIndex] = useState(0);
  const queue = useApi(
    () => api.cells(runId, { status: "needs_review", reviewed: false, threshold, attribute, q, offset, limit: PAGE_SIZE }),
    [runId, threshold, attribute, q, offset],
  );

  useEffect(() => {
    setOffset(0);
    setIndex(0);
  }, [runId, threshold, attribute, q]);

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
  // While a decision saves or the queue reloads, the list is about to change under the
  // reviewer, so moving and deciding wait until it settles.
  const busy = saving || queue.loading;

  useShortcuts(
    {
      j: () => setIndex(clampIndex(position + 1, items.length)),
      k: () => setIndex(clampIndex(position - 1, items.length)),
    },
    !busy,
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
  const activeThreshold = threshold ?? run?.threshold ?? 0.75;
  const sourceOrder = run?.sources.map((source) => source.name) ?? [];
  const filtered = attribute !== "" || q !== "";

  return (
    <div className="review">
      <header className="page-head">
        <h1>Review queue</h1>
        {run && <p className="page-sub">{run.method}</p>}
      </header>

      {summary.error && <LoadError what="the run summary" message={summary.error} />}
      {run && (
        <section className="statsbar" aria-label="Review status">
          <div className="triage-col">
            <TriageBar counts={run.counts} />
            {run.confidence_source === "agreement" && (
              <p className="hint">
                Confidence here is a source-agreement placeholder until the calibrated model lands in MS3.
              </p>
            )}
          </div>
          <div className="threshold">
            <label htmlFor="threshold">Auto-accept threshold</label>
            <div className="threshold-row">
              <input
                id="threshold"
                type="range"
                min={THRESHOLD_MIN}
                max={THRESHOLD_MAX}
                step={THRESHOLD_STEP}
                value={activeThreshold}
                onChange={(event) => setThreshold(Number(event.target.value))}
              />
              <output htmlFor="threshold">{activeThreshold.toFixed(2)}</output>
            </div>
            <p className="hint">Values at or above this confidence are accepted without review.</p>
          </div>
        </section>
      )}

      <div className="review-body">
        <section className="queue" aria-labelledby="queue-title">
          <h2 id="queue-title" className="visually-hidden">
            Values waiting for review
          </h2>
          <div className="queue-filters">
            <label className="field">
              <span>Attribute</span>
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
              <span>Company</span>
              <input
                type="search"
                placeholder="Search by name"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
          </div>

          {queue.error && <LoadError what="the review queue" message={queue.error} />}
          <ol className="queue-list" aria-busy={queue.loading}>
            {items.map((cell, i) => {
              const selected = cell === current;
              return (
                <li key={cell.cell_id}>
                  <button
                    type="button"
                    ref={selected ? selectedRef : undefined}
                    className={`queue-item${selected ? " is-selected" : ""}`}
                    aria-current={selected}
                    onClick={() => setIndex(i)}
                  >
                    <span className="qi-entity">{cell.entity_name}</span>
                    <span className="qi-confidence" title="Confidence">
                      {formatConfidence(cell.confidence)}
                    </span>
                    <span className="qi-detail">
                      <span className="qi-attribute">{titleOf(cell.attribute)}</span>
                      <span className="qi-value">{formatValue(cell.attribute, cell.fused_value)}</span>
                    </span>
                    <SourceLanes
                      order={sourceOrder}
                      backing={fusedSources(cell.options)}
                      present={sourcesWithValue(cell.options)}
                    />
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
              threshold={activeThreshold}
              saving={busy}
              onDecide={decide}
            />
          ) : (
            queue.data && (
              <div className="sheet empty">
                {filtered ? (
                  <p>No values match these filters. Clear the search or pick another attribute.</p>
                ) : (
                  <p>
                    Nothing is waiting for review at threshold {activeThreshold.toFixed(2)}.{" "}
                    <Link to={runPagePath(runId, "export", threshold)}>Export the records</Link>, or raise the threshold
                    to review more values.
                  </p>
                )}
              </div>
            )
          )}
          <footer className="detail-foot">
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
            <p>Every decision is logged with its confidence, sources, and reviewer.</p>
            <p className="shortcuts">
              Keys: <kbd>j</kbd> <kbd>k</kbd> move, <kbd>1</kbd>–<kbd>9</kbd> choose a value, <kbd>a</kbd> accept,{" "}
              <kbd>e</kbd> edit, <kbd>u</kbd> mark unresolved.
            </p>
          </footer>
        </section>
      </div>
    </div>
  );
}
