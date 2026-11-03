#!/bin/bash

echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

echo "$@"

# Activate virtual environment
source /home/app/.venv/bin/activate

if [ "$#" -eq 0 ]; then
    # Keep a shell open
    exec /bin/bash
fi
case "$1" in
    # A script or a Python option, e.g. `cli.py` (Compose's command) or `-m pytest -q`, goes to Python.
    *.py | -*) uv run python "$@" ;;  # quoted, so arguments with spaces stay whole
    # Any other command runs as given, e.g. `pytest -q` or `bash -c "..."`.
    *) exec "$@" ;;
esac
