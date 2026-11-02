#!/bin/bash

echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

echo "$@"

# Activate virtual environment
source /home/app/.venv/bin/activate

if [ "$#" -eq 0 ];
then
    # Keep a shell open
    exec /bin/bash
else
  uv run python "$@"  # quoted, so arguments with spaces stay whole
fi
