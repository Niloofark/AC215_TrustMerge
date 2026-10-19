// How the review card shows the sources behind a candidate option.

/**
 * A combined key-people list: no source gives it whole (support 0), yet it credits the sources
 * whose lists it combines (see OptionOut.sources).
 */
export function isCombined(option: { sources: string[]; support: number }): boolean {
  return option.support === 0 && option.sources.length > 0;
}

/**
 * Each source backs a combined list by construction, so it gets no share: 2 of 2 would read as
 * full agreement while its confidence stays low.
 */
export function optionBacking(
  option: { sources: string[]; support: number },
  nSources: number,
): { label: string; share: number | null } {
  if (isCombined(option)) return { label: `combines ${option.sources.join(", ")}`, share: null };
  return { label: option.sources.join(", ") || "no source", share: nSources > 0 ? option.sources.length / nSources : 0 };
}
