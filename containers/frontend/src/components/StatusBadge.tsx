import type { Status } from "../api/client";
import { STATUS_INFO } from "../utils/status";

/** Status as a small label wearing the same treatment as the values it describes. */
export function StatusBadge({ status }: { status: Status }) {
  const info = STATUS_INFO[status];
  return (
    <span className={`badge tone-${info.tone}`}>
      {info.mark && <span aria-hidden="true">{info.mark}</span>}
      {info.label}
    </span>
  );
}
