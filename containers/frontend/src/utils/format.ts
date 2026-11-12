// Display formatting for values coming from the API. All functions are pure
// so they can be unit tested.

const MONEY_UNITS: [number, string][] = [
  [1e12, "T"],
  [1e9, "B"],
  [1e6, "M"],
  [1e3, "K"],
];

/** Attributes stored as whole US$ amounts. */
export const MONEY_ATTRIBUTES = new Set(["assets", "revenue"]);

/** "105700000000" -> "$105.7B". Text that is not a number comes back unchanged. */
export function formatMoney(raw: string): string {
  const text = raw.trim();
  if (text === "") return "";
  const amount = Number(text);
  if (!Number.isFinite(amount)) return raw;
  const sign = amount < 0 ? "-" : "";
  const size = Math.abs(amount);
  for (const [unit, suffix] of MONEY_UNITS) {
    if (size >= unit) return `${sign}$${(size / unit).toFixed(1)}${suffix}`;
  }
  return `${sign}$${size.toLocaleString("en-US")}`;
}

/** The attribute whose value is a JSON list of names. */
export const NAME_LIST_ATTRIBUTES = new Set(["keypeople"]);

/** A value that is a JSON list of strings, such as key people's '["Ann Lee", "Raj Rao"]'; undefined for anything else. */
function parseNames(raw: string): string[] | undefined {
  if (!raw.trimStart().startsWith("[")) return undefined;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (Array.isArray(parsed) && parsed.length > 0 && parsed.every((name) => typeof name === "string")) return parsed;
  } catch {
    // Not JSON: shown as it is.
  }
  return undefined;
}

/**
 * Formats a cell value for display, based on its attribute: money as $1.2B, key people's list of names as "Ann Lee, Raj Rao".
 * Any other attribute is shown as it is.
 * Display only; what is edited or sent to the API stays the raw value.
 */
export function formatValue(attribute: string, raw: string): string {
  if (MONEY_ATTRIBUTES.has(attribute)) return formatMoney(raw);
  if (NAME_LIST_ATTRIBUTES.has(attribute)) return parseNames(raw)?.join(", ") ?? raw;
  return raw;
}

/** The raw amount is worth showing next to the display value only when they differ; a list of names has none. */
export function rawIfDifferent(attribute: string, raw: string): string | undefined {
  return MONEY_ATTRIBUTES.has(attribute) && formatMoney(raw) !== raw ? Number(raw).toLocaleString("en-US") : undefined;
}

/** Share of a total as a whole percentage, e.g. (41, 312) -> "13%". */
export function formatPercent(part: number, total: number): string {
  if (total <= 0) return "0%";
  const percent = (part / total) * 100;
  if (percent > 0 && percent < 1) return "<1%";
  if (percent > 99 && percent < 100) return ">99%";
  return `${Math.round(percent)}%`;
}

/** Accuracy in [0, 1] with one decimal, e.g. 0.5376 -> "53.8%". */
export function formatAccuracy(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

/** Confidence in [0, 1] with two decimals; a missing confidence means no source gave a value. */
export function formatConfidence(value: number | null | undefined): string {
  return value === null || value === undefined ? "none" : value.toFixed(2);
}

/** A threshold with two decimals, or three when it is not a whole hundredth (a model's 0.957 is not 0.96). */
export function formatThreshold(value: number): string {
  return Math.abs(value * 100 - Math.round(value * 100)) < 1e-9 ? value.toFixed(2) : value.toFixed(3);
}

export function formatCount(value: number): string {
  return value.toLocaleString("en-US");
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

export function isUrl(text: string): boolean {
  return /^https?:\/\//i.test(text);
}

function decode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/**
 * Record ids are often long URLs. Keep the host and the last path segment:
 * "http://dbpedia.org/resource/Pixar_Canada" -> "dbpedia.org/…/Pixar_Canada".
 * Ids that are not URLs, like "fullcontact_142", are returned unchanged.
 */
export function shortRecordId(id: string): string {
  if (!isUrl(id)) return id;
  let url: URL;
  try {
    url = new URL(id);
  } catch {
    return id;
  }
  const host = url.hostname.replace(/^www\./, "");
  const parts = url.pathname.split("/").filter(Boolean);
  const last = parts.at(-1);
  if (!last) return host;
  return parts.length > 1 ? `${host}/…/${decode(last)}` : `${host}/${decode(last)}`;
}
