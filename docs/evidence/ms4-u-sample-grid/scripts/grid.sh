#!/usr/bin/env bash
# Grid over U_SAMPLE_PAIRS x seed, on the benchmark and upload chunk 000.
set -uo pipefail
WT=$1; EXP=$2
PY=$WT/containers/matching/.venv/bin/python
BASE="$WT/data/raw/madi/use cases/companies/base/input"
mk() { local d=$EXP/variants/$1; rm -rf "$d"; mkdir -p "$d"
  rsync -a --exclude .venv --exclude tests --exclude .pytest_cache --exclude __pycache__ "$WT/containers/matching/" "$d/"
  sed -i -E "s/^U_SAMPLE_PAIRS = .*/U_SAMPLE_PAIRS = $2/; s/^SEED = .*/SEED = $3/" "$d/cli.py"; }
run() { local v=$EXP/variants/$1 out=$EXP/out/$3; rm -rf "$out"; mkdir -p "$out"
  if [ "$2" = bench ]; then nd=$WT/data/normalized; lab="$BASE/entitymatching"; else nd=$EXP/job/chunks/000/normalized; lab=$EXP/job/labels-empty; fi
  ( cd "$v" && /usr/bin/time -v "$PY" cli.py all --normalized-dir "$nd" --schema "$BASE/schemamatching/target_schema.json" \
      --labels-dir "$lab" --out-dir "$out/matching" --workers 1 ) > "$out/log.txt" 2> "$out/time.txt"
  local rc=$?
  echo "$(date +%T) $3 exit=$rc $(grep -E 'Maximum resident' "$out/time.txt" | tr -s ' ')"; }
for seed in 1 2 3 4 5; do
  for cap in 500000 1000000 2000000 3000000 5000000 7500000 10000000; do
    v=g${cap}_s$seed; mk $v $cap $seed
    run $v bench g_bench_${cap}_s$seed; run $v upload g_upload_${cap}_s$seed
    rm -rf "$EXP/variants/$v"
  done
  echo "SEED-DONE $seed"
done
echo GRID-DONE
