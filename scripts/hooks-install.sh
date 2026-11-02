#!/bin/bash
# Enable the repository's Git hooks (.githooks) in this clone without replacing existing hooks.
# Pre-commit checks staged changes for whitespace errors and, when API files are staged, runs the API's Ruff
# checks; pre-push runs scripts/check.sh. Both use the development containers, so they need Docker running.
# To disable them, run: git config --local --unset core.hooksPath
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh hooks-install.sh`
set -eo pipefail

if [ "$#" -gt 0 ]; then
    echo "Usage: scripts/hooks-install.sh   (no options) set core.hooksPath to .githooks in this clone" >&2
    case "$1" in -h | --help) exit 0 ;; *) exit 2 ;; esac
fi

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
cd "$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"

configured="$(git config --get core.hooksPath || true)"
case "$configured" in
    .githooks) ;;
    "")
        for hook in "$(git rev-parse --git-path hooks)"/*; do
            case "$hook" in *.sample) continue ;; esac
            if [ -f "$hook" ] && [ -x "$hook" ]; then
                echo "Existing Git hook found: $hook. Integrate it before enabling .githooks." >&2
                exit 1
            fi
        done ;;
    *)
        echo "core.hooksPath is already set to '$configured'. Integrate those hooks before enabling .githooks." >&2
        exit 1 ;;
esac
git config --local core.hooksPath .githooks
echo "Enabled pre-commit and pre-push hooks for this clone."
