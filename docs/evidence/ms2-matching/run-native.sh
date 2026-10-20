#!/bin/bash
# The commands behind this evidence: matching, fusion on its clusters and on the gold clusters, then tm-eval,
# each in its container's locked uv environment (no Docker). Usage: bash run-native.sh <scratch folder>
# The copied logs write the scratch folder as <scratch> and the repository root as <repo>.
set -euo pipefail
SCRATCH="$(mkdir -p "$1" && cd "$1" && pwd)"
REPO="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export GIT_SHA="$(git -C "$REPO" rev-parse HEAD)"
B="$REPO/data/raw/madi"

cd "$REPO/containers/matching"
/usr/bin/time -v uv run --locked --python 3.12 python cli.py --normalized-dir "$REPO/data/normalized" \
    --schema "$B/use cases/companies/base/input/schemamatching/target_schema.json" \
    --out-dir "$SCRATCH/matching" > "$SCRATCH/matching.log" 2>&1

cd "$REPO/containers/fusion"
for c in pipeline gold; do
    uv run --locked --python 3.12 fusion-run --method tuned --split validation --clusters "$c" --bench "$B" \
        --normalized-dir "$REPO/data/normalized" --membership "$SCRATCH/matching/membership.csv" \
        --pairs "$SCRATCH/matching/pairs.csv" --out-root "$SCRATCH/runs" \
        --run-id "native_tuned_validation_$c" > "$SCRATCH/fusion-$c.log" 2>&1
done

cd "$REPO/containers/evaluation"
uv run --locked --python 3.12 tm-eval matching --membership "$SCRATCH/matching/membership.csv" --name splink \
    --bench "$B" --out-root "$SCRATCH/eval" > "$SCRATCH/eval.log" 2>&1
for c in pipeline gold; do
    uv run --locked --python 3.12 tm-eval fusion --run "$SCRATCH/runs/native_tuned_validation_$c" --bench "$B" \
        --out-root "$SCRATCH/eval" >> "$SCRATCH/eval.log" 2>&1
done
echo DONE
