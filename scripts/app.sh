#!/bin/bash
# Start, stop or follow the review application (the API on :9000, the web app on :3000, the job queue and a worker)
# with Docker Compose. Runs from any folder. Needs Docker with Compose 2.20.0 or newer.
# Several copies can run side by side: set COMPOSE_PROJECT_NAME, TM_API_PORT and TM_WEB_PORT (see docker-compose.yml).
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh app.sh`
set -eo pipefail

usage() {
    cat >&2 <<'EOF2'
Usage: scripts/app.sh <command>   (-h for this help)
  up [--no-build]  build and start the API (:9000), the review app (:3000), the job queue (Redis) and one worker;
                   --no-build starts the images that are already built
  down             stop the app and remove any exited pipeline containers
  logs             follow the API, app and worker logs
  workers <N>      run N workers (each matching run needs about 8 GiB of memory, so N x 8 GiB + 2 GiB for Docker)
EOF2
}

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

case "$1" in
    -h | --help)
        usage ;;
    up)
        build=(--build)
        if [ "$#" -eq 2 ] && [ "$2" = "--no-build" ]; then build=(); elif [ "$#" -gt 1 ]; then usage; exit 2; fi
        docker compose up "${build[@]}" -d api frontend redis worker
        # The host ports are fixed unless TM_API_PORT or TM_WEB_PORT is 0 (a free port), so ask Compose.
        echo "Review app: http://localhost:$(docker compose port frontend 80 | sed 's/.*://')   API docs: http://localhost:$(docker compose port api 9000 | sed 's/.*://')/docs" ;;
    down)
        if [ "$#" -gt 1 ]; then usage; exit 2; fi
        docker compose --profile pipeline --profile matching down ;;
    logs)
        if [ "$#" -gt 1 ]; then usage; exit 2; fi
        docker compose logs -f api frontend worker ;;
    workers)
        case "$2" in '' | *[!0-9]* | 0) usage; exit 2 ;; esac
        if [ "$#" -gt 2 ]; then usage; exit 2; fi
        docker compose up -d --no-deps --scale worker="$2" worker ;;
    *)
        usage
        exit 2 ;;
esac
