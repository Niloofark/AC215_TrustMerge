import type { RecordOut } from "../api/client";

/** Prefer a populated cell in table order, then the first available empty cell. */
export function defaultProvenanceCell(records: RecordOut[], attributes: string[]) {
  const orderedCells = records.flatMap((record) => {
    // The schema controls table order; use stable keys while it is unavailable.
    const names = attributes.length ? attributes : Object.keys(record.cells).sort();
    return names.flatMap((name) => record.cells[name] ? [record.cells[name]] : []);
  });
  return orderedCells.find((cell) => cell.value.trim() !== "") ?? orderedCells[0];
}
