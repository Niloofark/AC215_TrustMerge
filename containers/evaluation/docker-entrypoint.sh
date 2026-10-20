#!/bin/bash
# Container start-up script.
# No arguments: show the tm-eval help. Arguments: run them, e.g.
#   tm-eval fusion --run /data/runs/<run_id>  |  tm-eval matching --membership /data/matching/v0/membership.csv  |  bash
set -e  # stop on the first error
echo "evaluation container | python $(python --version 2>&1) | data at /data"
if [ $# -eq 0 ]; then
  exec tm-eval --help
fi
exec "$@"  # exec: the command replaces this shell, so it receives stop signals directly
