import type { Option } from "../api/client";

type Props = {
  /** Every source of the run, always in the same order. */
  order: string[];
  /** Sources that give this value. */
  backing: string[];
  /** Sources that give any value for this cell. */
  present: string[];
};

/**
 * One small square per source: filled when the source gives this value,
 * outlined when it gives a different one, faint when it gives nothing.
 * Shows at a glance why a value needs review.
 */
export function SourceLanes({ order, backing, present }: Props) {
  const describe = (source: string) =>
    backing.includes(source)
      ? `${source}: this value`
      : present.includes(source)
        ? `${source}: another value`
        : `${source}: no value`;
  const label = order.map(describe).join(", ");

  return (
    <span className="lanes" role="img" aria-label={label} title={label}>
      {order.map((source) => (
        <span
          key={source}
          className={
            "lane " +
            (backing.includes(source) ? "lane-same" : present.includes(source) ? "lane-other" : "lane-none")
          }
        />
      ))}
    </span>
  );
}

/** Sources that gave any value for a cell, across all its candidate options. */
export function sourcesWithValue(options: Option[]): string[] {
  return [...new Set(options.flatMap((option) => option.sources))];
}

/** Sources behind the value the pipeline picked. */
export function fusedSources(options: Option[]): string[] {
  return options.find((option) => option.is_selected)?.sources ?? [];
}
