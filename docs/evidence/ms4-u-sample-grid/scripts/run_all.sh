#!/usr/bin/env bash
# Runs every matching variant on the benchmark and on upload chunk 000, one at a time.
set -uo pipefail
WT=$1; EXP=$2
PY=$WT/containers/matching/.venv/bin/python
BASE="$WT/data/raw/madi/use cases/companies/base/input"
mk() { # name cap seed from(main|new)
  local d=$EXP/variants/$1; rm -rf "$d"; mkdir -p "$d"
  rsync -a --exclude .venv --exclude tests --exclude .pytest_cache --exclude __pycache__ "$WT/containers/matching/" "$d/"
  [ "$4" = main ] && git -C "$WT" show origin/main:containers/matching/cli.py > "$d/cli.py"
  sed -i -E "s/^U_SAMPLE_PAIRS = .*/U_SAMPLE_PAIRS = $2/; s/^SEED = .*/SEED = $3/" "$d/cli.py"
  grep -E '^(U_SAMPLE_PAIRS|SEED) =' "$d/cli.py" | tr '\n' ' '; echo " <- $1"
}
run() { # variant dataset outname
  local v=$EXP/variants/$1 out=$EXP/out/$3; rm -rf "$out"; mkdir -p "$out"
  if [ "$2" = bench ]; then nd=$WT/data/normalized; lab="$BASE/entitymatching"; else nd=$EXP/job/chunks/000/normalized; lab=$EXP/job/labels-empty; fi
  echo "$(date +%T) start $3"
  ( cd "$v" && /usr/bin/time -v "$PY" cli.py all --normalized-dir "$nd" --schema "$BASE/schemamatching/target_schema.json" \
      --labels-dir "$lab" --out-dir "$out/matching" --workers 1 ) > "$out/log.txt" 2> "$out/time.txt"
  local rc=$?
  echo "$(date +%T) done  $3 exit=$rc $(grep -E 'Maximum resident|Elapsed' "$out/time.txt" | tr -s ' ' | tr '\n' ' ')"
}
mk main 100_000_000 0 main; mk c1m 1_000_000 1 new; mk c2m 2_000_000 1 new; mk c5m 5_000_000 1 new
mk c2m_s2 2_000_000 2 new; mk c2m_s3 2_000_000 3 new
for ds in bench upload; do
  for v in main c1m c2m c5m c2m_s2 c2m_s3; do run $v $ds ${ds}_$v; done
  run c2m $ds ${ds}_c2m_repeat
done
echo ALL-DONE
