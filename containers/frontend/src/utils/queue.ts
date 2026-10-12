// Pure helpers for moving through the paged review queue.

/** Keeps a list position inside [0, length - 1]; 0 for an empty list. */
export function clampIndex(index: number, length: number): number {
  return Math.max(0, Math.min(index, length - 1));
}

/** Offset of the last page that still has items, e.g. total 101 with page size 50 gives 100. */
export function lastPageOffset(total: number, pageSize: number): number {
  return Math.max(0, Math.ceil(total / pageSize) - 1) * pageSize;
}
