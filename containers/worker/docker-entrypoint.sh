#!/bin/bash
# Default: run the job worker. DEV=1: open a shell. Any arguments are run as a command, e.g. `tm-worker smoke`.
set -e

# On stderr, so a command's output can be redirected.
echo "TrustMerge worker container | $(python --version) | uv $(uv --version | cut -d' ' -f2)" >&2

if [ "$#" -gt 0 ]; then
    exec "$@"
elif [ "${DEV:-0}" = "1" ]; then
    echo "Dev shell. Run the checks with: pytest" >&2
    exec /bin/bash
else
    exec tm-worker
fi
