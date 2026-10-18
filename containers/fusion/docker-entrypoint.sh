#!/bin/bash
# Container start-up script.
# No arguments: the default pipeline step (tuned rules, validation split, gold clusters).
# Arguments: run them, e.g.  bash  |  fusion-run --method naive  |  uv run pytest
set -e  # stop on the first error
echo "fusion container | python $(python --version 2>&1) | data at /data"
if [ $# -eq 0 ]; then
  exec fusion-run --method tuned --split validation --clusters gold
fi
exec "$@"  # exec: the command replaces this shell, so it receives Ctrl-C/stop signals directly
