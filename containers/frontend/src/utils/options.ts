// How the review card shows the sources behind a candidate option.

type OptionSources = { sources: string[]; support: number };

/** A credited option no source gives as is: it has sources but support 0. */
const isCreditedWithoutSupport = (option: OptionSources) => option.support === 0 && option.sources.length > 0;

/**
 * A combined key-people list: no source gives it whole (support 0), yet it credits the sources
 * whose lists it combines (see OptionOut.sources).
 */
export function isCombined(attribute: string, option: OptionSources): boolean {
  return attribute === "keypeople" && isCreditedWithoutSupport(option);
}

/**
 * Any other attribute's option with support 0 and sources is a broad label (such as dbpedia's
 * "Telecommunication") that fusion mapped to this value: the source is credited behind it, but it
 * does not count as agreement.
 */
export function isBroadLabel(attribute: string, option: OptionSources): boolean {
  return attribute !== "keypeople" && isCreditedWithoutSupport(option);
}

/** The plain sentence for a broad label, worded like the API's evidence text. */
export function broadLabelNote(sources: string[]): string {
  return sources.length === 1
    ? `${sources[0]}'s label is broad; fusion maps it to this value, so it doesn't count as agreement`
    : `The labels from ${sources.join(", ")} are broad; fusion maps them to this value, so they don't count as agreement`;
}

/**
 * Each source backs a combined list or a mapped broad label without agreeing with it, so it gets
 * no share: 2 of 2 would read as full agreement while its confidence stays low. `note` explains
 * the missing share.
 */
export function optionBacking(
  attribute: string,
  option: OptionSources,
  nSources: number,
): { label: string; share: number | null; note: string | null } {
  if (isCombined(attribute, option)) {
    return { label: `combines ${option.sources.join(", ")}`, share: null, note: "No source gives this list whole" };
  }
  if (isBroadLabel(attribute, option)) {
    return { label: `${option.sources.join(", ")} · broad label`, share: null, note: broadLabelNote(option.sources) };
  }
  return { label: option.sources.join(", ") || "no source", share: nSources > 0 ? option.sources.length / nSources : 0, note: null };
}
