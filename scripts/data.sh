#!/bin/bash
# Version the pipeline's data with DVC (see "Data versioning" in the README). Runs from any folder.
# Needs uv on your computer: DVC is installed and pinned as a uv tool.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh data.sh`
set -eo pipefail

DVC_PACKAGE="dvc[gs]==3.67.1"

usage() {
    cat >&2 <<'EOF'
Usage: scripts/data.sh <command>   (-h for this help)
  setup [remote]   install the pinned DVC, run `dvc init` if needed, and optionally set the default remote
                   (e.g. gs://<bucket>/<path>)
  record           check for missing shared data and incomplete fusion runs, then update data/runs.dvc
  push             upload DVC-tracked data (the data/*.dvc pointers) to the default remote
  pull             download DVC-tracked data from the default remote
  status           show DVC-tracked data changed locally, then what differs from the default remote
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# The uv-installed binary, so the pinned version runs even if dvc is not on PATH.
dvc_bin() {
    printf '%s/dvc' "$(uv tool dir --bin)"
}

require_dvc() {
    if ! command -v uv >/dev/null 2>&1 || [ ! -x "$(dvc_bin)" ]; then
        echo "DVC is not installed. Run: scripts/data.sh setup" >&2
        exit 1
    fi
}

# Run a DVC command that needs the default remote, or explain how to set one.
with_remote() {
    require_dvc
    # Suppress gRPC transport info logs while retaining errors and caller overrides.
    export GRPC_VERBOSITY="${GRPC_VERBOSITY:-ERROR}"
    if ! "$(dvc_bin)" remote default >/dev/null 2>&1; then
        echo "No default DVC remote is configured. Set one with: scripts/data.sh setup gs://<bucket>/<path>" >&2
        exit 1
    fi
    "$(dvc_bin)" "$@"
}

command="$1"
if [ "$#" -gt 0 ]; then shift; fi
case "$command" in
    -h | --help)
        usage ;;
    setup)
        if [ "$#" -gt 1 ]; then usage; exit 2; fi
        uv tool install --python 3.12 "$DVC_PACKAGE"
        dvc="$(dvc_bin)"
        if [ -d .dvc ]; then
            echo "DVC is already initialized in this checkout."
        else
            "$dvc" init
        fi
        remote="$1"
        if [ -n "$remote" ]; then
            "$dvc" remote add --default --force storage "$remote"
        elif [ -z "$("$dvc" remote list)" ]; then
            echo "No DVC remote is configured. Set one with: scripts/data.sh setup gs://<bucket>/<path>"
        fi
        echo "DVC $("$dvc" --version) is set up. Commit any changes to .dvc/ and .dvcignore." ;;
    record)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        require_dvc
        for run in data/runs/*/; do
            if [ -f "${run}run.log" ] && [ ! -f "${run}manifest.json" ]; then
                echo "Incomplete fusion run: $run. Inspect and remove it before recording data/runs." >&2
                exit 1
            fi
        done
        "$(dvc_bin)" data status --granular --json data/runs | uv run --quiet --python 3.12 python -c '
import json, sys
status = json.load(sys.stdin)
unsafe = status.get("not_in_cache") or any(
    status.get(part, {}).get(kind)
    for part in ("committed", "uncommitted")
    for kind in ("deleted", "unknown", "renamed")
)
if unsafe:
    sys.exit(
        "Cannot record missing or unverifiable shared runs. Back up new local runs. "
        "If data/runs.dvc was rewritten, restore it from a trusted Git commit before "
        "using scripts/data.sh pull. Restore your complete new run folders, then retry."
    )
'
        "$(dvc_bin)" add data/runs ;;
    push | pull)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        with_remote "$command" ;;
    status)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        with_remote status
        with_remote status --cloud ;;
    *)
        usage
        exit 2 ;;
esac
