import type { RunSummary } from "../api/client";
import { formatCount, formatPercent } from "../utils/format";
import type { Tone } from "../utils/status";

type Counts = RunSummary["counts"];

/** Pipeline outcomes at the selected threshold, before reviewer decisions. */
export function TriageBar({ counts }: { counts: Counts }) {
  const { total } = counts;

  return (
    <dl className="triage-stats">
      <Stat tone="auto" label="Auto-accepted" value={counts.auto_accepted} total={total} />
      <Stat tone="review" label="Needs review" value={counts.needs_review} total={total} />
      <Stat tone="unresolved" label="No source value" value={counts.unresolved} total={total} />
    </dl>
  );
}

function Stat({ tone, label, value, total }: { tone: Tone; label: string; value: number; total: number }) {
  return (
    <div className="stat">
      <dt>
        <span className={`swatch tone-${tone}`} aria-hidden="true" />
        {label}
      </dt>
      <dd>
        <strong>{formatPercent(value, total)}</strong>
        <span>{formatCount(value)} values</span>
      </dd>
    </div>
  );
}
