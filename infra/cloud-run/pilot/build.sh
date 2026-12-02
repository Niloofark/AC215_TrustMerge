#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
revision=$(git rev-parse HEAD)
if ! git diff --quiet "$revision" -- infra/cloud-run/pilot containers data/raw/madi; then
    echo "Warning: the pilot build uses HEAD. Local edits are excluded." >&2
fi
base=trustmerge-ms4-pilot-base:local
git archive "$revision:containers" | docker build --platform linux/amd64 --target runtime -t "$base" -f worker/Dockerfile -
git archive "$revision" -- infra/cloud-run/pilot/Dockerfile infra/cloud-run/pilot/run.py infra/cloud-run/pilot/one-company.csv \
    containers/worker/tests/fixtures/baseline_small containers/worker/tests/fixtures/upload_small_spec.json \
    data/raw/madi/SOURCE.md 'data/raw/madi/use cases/companies/base/input/schemamatching' |
    docker build --platform linux/amd64 --build-arg "WORKER_IMAGE=$base" -t trustmerge-ms4-pilot:local \
        -f infra/cloud-run/pilot/Dockerfile -
