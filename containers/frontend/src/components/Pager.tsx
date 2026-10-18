import { formatCount } from "../utils/format";

type Props = { offset: number; limit: number; total: number; onChange: (offset: number) => void };

export function Pager({ offset, limit, total, onChange }: Props) {
  const end = Math.min(offset + limit, total);
  return (
    <div className="pager">
      <span>{total === 0 ? "None" : `${formatCount(offset + 1)}–${formatCount(end)} of ${formatCount(total)}`}</span>
      <button type="button" className="button small" aria-label="Previous page" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        ‹
      </button>
      <button type="button" className="button small" aria-label="Next page" disabled={end >= total} onClick={() => onChange(offset + limit)}>
        ›
      </button>
    </div>
  );
}
