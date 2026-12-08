#!/usr/bin/env bash
# Time each cap (seed 1) with the final code, and check its files match the grid's run of the same cap and seed.
set -uo pipefail
WT=$1; EXP=$2; PY=$WT/containers/matching/.venv/bin/python; BASE="$WT/data/raw/madi/use cases/companies/base/input"
for cap in 500000 1000000 2000000 3000000 5000000 7500000 10000000; do
  d=$EXP/variants/t$cap; rm -rf "$d"; mkdir -p "$d"
  rsync -a --exclude .venv --exclude tests --exclude __pycache__ "$WT/containers/matching/" "$d/"
  sed -i -E "s/^U_SAMPLE_PAIRS = .*/U_SAMPLE_PAIRS = $cap/; s/^SEED = .*/SEED = 1/" "$d/cli.py"
  for ds in bench upload; do
    out=$EXP/out/t_${ds}_${cap}; rm -rf "$out"; mkdir -p "$out"
    if [ $ds = bench ]; then nd=$WT/data/normalized; lab="$BASE/entitymatching"; else nd=$EXP/job/chunks/000/normalized; lab=$EXP/job/labels-empty; fi
    ( cd "$d" && /usr/bin/time -v "$PY" cli.py all --normalized-dir "$nd" --schema "$BASE/schemamatching/target_schema.json" --labels-dir "$lab" --out-dir "$out/matching" --workers 1 ) > "$out/log.txt" 2> "$out/time.txt"
    same=yes; for f in membership.csv pairs.csv; do cmp -s "$out/matching/$f" "$EXP/out/g_${ds}_${cap}_s1/matching/$f" || same=NO; done
    echo "$ds $cap $(grep -E 'Elapsed' $out/time.txt | awk '{print $NF}') $(grep 'Maximum res' $out/time.txt | awk '{print $NF}') same_as_pinned=$same"
  done
  rm -rf "$d"
done
