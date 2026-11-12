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

/**
 * The sources whose own label agrees with the option. `support` counts the candidates that state the
 * value as it is, and a source may have several candidates, so it is capped at the credited sources.
 */
export function agreeingSources(option: OptionSources): number {
  return Math.min(option.support, option.sources.length);
}

/**
 * An option that some sources state as it is and others reach only through a broad label that fusion
 * mapped to it (support above 0, fewer agreeing sources than credited ones). The response does not say
 * which credited source is the broad one, so the app does not name it.
 */
export function isMixed(attribute: string, option: OptionSources): boolean {
  return attribute !== "keypeople" && option.support > 0 && option.sources.length > agreeingSources(option);
}

/** How many sources agree with a mixed option, and how many more only give a broad label for it. */
export function mixedNote(option: OptionSources, nSources: number): string {
  const broad = option.sources.length - agreeingSources(option);
  return (
    `${agreeingSources(option)} of ${nSources} ${nSources === 1 ? "source agrees" : "sources agree"}; ` +
    `${broad} more ${broad === 1 ? "gives a broad label that fusion maps" : "give broad labels that fusion maps"} to this value`
  );
}

/** The plain sentence for a broad label, in the spirit of the API's evidence text but worded for the card. */
export function broadLabelNote(sources: string[]): string {
  return sources.length === 1
    ? `${sources[0]}'s label is broad; fusion maps it to this value, so it doesn't count as agreement`
    : `The labels from ${sources.join(", ")} are broad; fusion maps them to this value, so they don't count as agreement`;
}

/**
 * Each source backs a combined list or a mapped broad label without agreeing with it, so it gets
 * no share: 2 of 2 would read as full agreement while its confidence stays low. `note` explains
 * the missing share. A mixed option's share counts only the sources that agree.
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
  const share = nSources > 0 ? agreeingSources(option) / nSources : 0;
  if (isMixed(attribute, option)) {
    const broad = option.sources.length - agreeingSources(option);
    return {
      label: `${option.sources.join(", ")} · ${broad} broad ${broad === 1 ? "label" : "labels"}`,
      share,
      note: mixedNote(option, nSources),
    };
  }
  return { label: option.sources.join(", ") || "no source", share, note: null };
}
