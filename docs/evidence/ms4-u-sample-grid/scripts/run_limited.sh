#!/usr/bin/env bash
# Upload chunk 000 under the cloud worker's limits: 4 cores, 10 GiB, no swap. Arg 3: where DuckDB spills (disk|shm).
set -uo pipefail
WT=$1; EXP=$2
PY=$WT/containers/matching/.venv/bin/python
BASE="$WT/data/raw/madi/use cases/companies/base/input"
one() { # variant spill name
  local out=$EXP/out/$3 cwd; rm -rf "$out"; mkdir -p "$out"
  if [ "$2" = shm ]; then cwd=/dev/shm/tm-usample-$3; else cwd=$out/cwd; fi
  rm -rf "$cwd"; mkdir -p "$cwd"
  echo "$(date +%T) start $3"
  systemd-run --user --scope -q -p MemoryMax=10G -p MemorySwapMax=0 bash -c '
    cg=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
    cd "$1" && timeout 1200 taskset -c 0-3 "$2" "$3/cli.py" all --normalized-dir "$4/job/chunks/000/normalized" \
      --schema "$5/schemamatching/target_schema.json" --labels-dir "$4/job/labels-empty" --out-dir "$6/matching" --workers 1 > "$6/log.txt" 2>&1
    rc=$?
    echo "exit=$rc peak=$(( $(cat $cg/memory.peak) / 1048576 ))MiB $(tr "\n" " " < $cg/memory.events)"
  ' _ "$cwd" "$PY" "$EXP/variants/$1" "$EXP" "$BASE" "$out" > "$out/cg.txt" 2>&1
  echo "$(date +%T) done  $3 $(cat "$out/cg.txt" | tr '\n' ' ')"
  rm -rf "$cwd"
}
one main disk lim_main_disk
one main shm  lim_main_shm
one c5m  shm  lim_c5m_shm
echo ALL-DONE
