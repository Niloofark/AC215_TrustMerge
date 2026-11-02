#!/bin/bash
# Run the pipeline steps as one-off Docker Compose containers. Runs from any folder; needs Docker with
# Compose 2.20.0 or newer, and Git to record the commit in run manifests.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh pipeline.sh`
set -eo pipefail

usage() {
    cat >&2 <<'EOF'
Usage: scripts/pipeline.sh <command> [options]   (-h for this help)
  run                  ingestion, matching and fusion with matching's clusters, then start the app
  ingest               rebuild ingestion and rewrite data/normalized from data/raw (no Gemini call)
  match                rebuild matching and rewrite data/matching from data/normalized
  fusion [options]     rebuild fusion and run it alone into data/runs; options default to
                       --method tuned --split validation --clusters gold
  eval <args>          grade into data/eval, e.g. `eval fusion --run /data/runs/<run_id>`
                       or `eval matching --membership /data/matching/membership.csv`
  import-p1 [madi_dir] import the stored P1 output into data/runs/p1_stored
                       (madi_dir defaults to $MADI_DIR, then data/raw/madi; relative to the repo root)
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# The commit recorded in run manifests, marked -dirty when the code differs from it.
# Re-recording the run pointer (data/runs.dvc) does not change the code in the images.
export_git_sha() {
    GIT_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
    if [ -z "$GIT_SHA" ] && [ "$1" = required ]; then
        echo "Cannot read the Git commit, which the run's manifests record. Run this from a Git clone." >&2
        exit 1
    fi
    if [ -n "$GIT_SHA" ] && [ -n "$(git status --porcelain -- . ':(exclude)data/runs.dvc' 2>/dev/null)" ]; then
        GIT_SHA="$GIT_SHA-dirty"
    fi
    export GIT_SHA
}

# For the commands that take no options, so a mistyped option never runs the default and overwrites data.
no_options() {
    if [ "$#" -gt 0 ]; then
        echo "scripts/pipeline.sh $command takes no options (got: $*)." >&2
        usage
        exit 2
    fi
}

command="$1"
if [ "$#" -gt 0 ]; then shift; fi
case "$command" in
    -h | --help)
        usage ;;
    run)
        no_options "$@"
        export COMPOSE_PROFILES=pipeline,matching
        export_git_sha required
        # Each stage runs with --no-deps, so a failure stops the run before the next stage.
        docker compose run --rm --build --no-deps -T ingestion
        docker compose run --rm --build --no-deps -T matching
        docker compose run --rm --build --no-deps -T fusion fusion-run --method tuned --split validation --clusters pipeline
        docker compose up --build -d --no-deps --wait api frontend
        echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs" ;;
    ingest)
        no_options "$@"
        docker compose run --rm --build -T ingestion ;;
    match)
        no_options "$@"
        export_git_sha
        docker compose --profile pipeline run --rm --build --no-deps -T matching ;;
    fusion)
        if [ "$#" -eq 0 ]; then set -- --method tuned --split validation --clusters gold; fi
        export_git_sha
        # --build: the code is baked into the image, so the recorded commit must match the image it runs.
        docker compose --profile pipeline run --rm --build --no-deps fusion fusion-run "$@" ;;
    eval)
        if [ "$#" -eq 0 ]; then usage; exit 2; fi
        export_git_sha
        # --build: the code is baked into the image, so rebuild it (cached layers make this quick) to grade with this code.
        docker compose --profile eval run --rm --build --no-deps evaluation tm-eval "$@" ;;
    import-p1)
        case "$1" in -h | --help) usage; exit 0 ;; esac
        if [ "$#" -gt 1 ]; then usage; exit 2; fi
        # A relative path, given here or in MADI_DIR, is resolved from the repository root.
        madi_dir="${1:-${MADI_DIR:-data/raw/madi}}"
        madi_dir="$(CDPATH='' cd -- "$madi_dir" && pwd)"
        docker compose run --rm --no-deps -v "$madi_dir:/madi:ro" api \
            tm-import-pydi \
            --fused "/madi/use cases/companies/base/output/data_fusion/fused.csv" \
            --debug "/madi/use cases/companies/base/output/data_fusion/debug_fusion.jsonl" \
            --scores "/madi/use cases/companies/base/output/data_fusion/fusion_scores_v2.json" \
            --out /data/runs/p1_stored \
            --method "P1 (MaDI-Bench stored output)" \
            --description "Human-designed PyDI pipeline from the MaDI-Bench paper, Companies base task." ;;
    *)
        usage
        exit 2 ;;
esac
