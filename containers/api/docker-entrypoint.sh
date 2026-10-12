#!/bin/bash
# Default: serve the API. DEV=1: open a shell (run `uvicorn_server` there for hot reload).
# Any arguments are run as a command, e.g. `docker run trustmerge-api tm-import-pydi --help`.
set -e

echo "TrustMerge API container | $(python --version) | uv $(uv --version | cut -d' ' -f2)"
source /.venv/bin/activate

uvicorn_server() {
    uvicorn trustmerge_api.main:app --host 0.0.0.0 --port "${PORT:-9000}" --reload --reload-dir src "$@"
}
export -f uvicorn_server

if [ "$#" -gt 0 ]; then
    exec "$@"
elif [ "${DEV:-0}" = "1" ]; then
    echo "Dev shell. Start the server with: uvicorn_server"
    exec /bin/bash
else
    exec uvicorn trustmerge_api.main:app --host 0.0.0.0 --port "${PORT:-9000}"
fi
