#!/bin/bash
# Start, stop or follow the review application (the API on :9000 and the web app on :3000) with Docker Compose.
# Runs from any folder. Needs Docker with Compose 2.20.0 or newer.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh app.sh`
set -eo pipefail

usage() {
    cat >&2 <<'EOF'
Usage: scripts/app.sh <command>   (-h for this help)
  up      build and start the API (:9000) and the review app (:3000)
  down    stop the app and remove any exited pipeline containers
  logs    follow the API and app logs
EOF
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ "$#" -gt 1 ]; then usage; exit 2; fi
case "$1" in
    -h | --help)
        usage ;;
    up)
        docker compose up --build -d api frontend
        echo "Review app: http://localhost:3000   API docs: http://localhost:9000/docs" ;;
    down)
        docker compose --profile pipeline --profile matching down ;;
    logs)
        docker compose logs -f api frontend ;;
    *)
        usage
        exit 2 ;;
esac
