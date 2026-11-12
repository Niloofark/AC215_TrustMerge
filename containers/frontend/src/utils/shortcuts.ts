// Whether single-key shortcuts are on is remembered in localStorage, like the reviewer's name. They are off by default:
// a stray key records a decision in the shared log, and the app has no undo. Storage can be unavailable (private
// windows, blocked site data), so every access is wrapped and the shortcuts stay off without it.
const KEY = "trustmerge.shortcuts";

export function loadShortcuts(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "on";
  } catch {
    return false;
  }
}

export function saveShortcuts(on: boolean): void {
  try {
    window.localStorage.setItem(KEY, on ? "on" : "off");
  } catch {
    // Not stored: the choice holds for this visit only.
  }
}
