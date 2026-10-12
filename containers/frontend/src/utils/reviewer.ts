// The reviewer's name is remembered in localStorage so it survives reloads.
// Storage can be unavailable (private windows, blocked site data), so every
// access is wrapped and the app keeps working without it.
const KEY = "trustmerge.reviewer";

export function loadReviewer(): string {
  try {
    return window.localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveReviewer(name: string): void {
  try {
    window.localStorage.setItem(KEY, name);
  } catch {
    // Not stored: the name is kept for this visit only.
  }
}
