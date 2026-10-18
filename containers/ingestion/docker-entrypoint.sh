#!/bin/bash

echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

args="$@"
echo $args

# Activate virtual environment
source /home/app/.venv/bin/activate

if [[ -z ${args} ]]; 
then
    # Keep a shell open
    exec /bin/bash
else
  uv run python $args
fi
