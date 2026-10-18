import type { RunSummary } from "../api/client";
import { formatCount, formatPercent } from "../utils/format";
import type { Tone } from "../utils/status";

type Counts = RunSummary["counts"];

/**
 * How the run's values split at the current threshold. The needs-review part
 * turns from highlighter yellow to reviewer blue as decisions are made.
 */
export function TriageBar({ counts }: { counts: Counts }) {
  const { total } = counts;
  const reviewedInQueue = counts.needs_review - counts.pending_review;
  const segments: { tone: Tone; value: number; label: string }[] = [
    { tone: "auto", value: counts.auto_accepted, label: "Auto-accepted" },
    { tone: "reviewer", value: reviewedInQueue, label: "Needs review, reviewed" },
    { tone: "review", value: counts.pending_review, label: "Needs review, pending" },
    { tone: "unresolved", value: counts.unresolved, label: "Unresolved" },
  ];

  return (
    <div className="triage">
      <div className="triage-bar">
        {segments
          .filter((segment) => segment.value > 0)
          .map((segment) => (
            <span
              key={segment.label}
              className={`triage-seg tone-${segment.tone}`}
              style={{ flexGrow: segment.value }}
              title={`${segment.label}: ${formatCount(segment.value)} (${formatPercent(segment.value, total)})`}
            />
          ))}
      </div>
      <dl className="triage-stats">
        <Stat tone="auto" label="Auto-accepted" value={counts.auto_accepted} total={total} />
        <Stat tone="review" label="Needs review" value={counts.needs_review} total={total} />
        <Stat tone="unresolved" label="Unresolved" value={counts.unresolved} total={total} />
        <Stat tone="reviewer" label="Reviewed" value={counts.reviewed} />
        <Stat label="Pending" value={counts.pending_review} />
      </dl>
    </div>
  );
}

function Stat({ tone, label, value, total }: { tone?: Tone; label: string; value: number; total?: number }) {
  return (
    <div className="stat">
      <dt>
        {tone && <span className={`swatch tone-${tone}`} aria-hidden="true" />}
        {label}
      </dt>
      <dd>
        <strong>{formatCount(value)}</strong>
        {total !== undefined && <span className="stat-share">{formatPercent(value, total)}</span>}
      </dd>
    </div>
  );
}
