#!/bin/bash
# Measure the job flow's throughput: run one CSV as a job with 1, 2, ... workers and report rows per minute, the time
# and each worker's peak memory. It starts its own Compose project, so it never touches another copy of the app.
# Run it on a quiet machine, inside:  flock "${XDG_RUNTIME_DIR:-$HOME}/.trustmerge-e2e.lock" -c 'scripts/throughput.sh ...'
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh throughput.sh`
set -eo pipefail

usage() {
    cat >&2 <<'EOF2'
Usage: scripts/throughput.sh --file <csv> --mapping <json> [options]   (-h for this help)
  --file <csv>         the upload to run
  --mapping <json>     its job spec: {"source_name": ..., "mappings": [{"source_column": ..., "target_column": ...}]}
  --workers "1 2"      worker counts to measure, one job each (default "1")
  --chunk-rows <n>     TM_CHUNK_ROWS for those jobs (default 2000)
    --compare            then run the same file as one chunk (TM_CHUNK_ROWS=20000), and count records in different clusters
                       from the first measured job
  --warmup-rows <n>    rows of the file for the untimed first job that trains the benchmark pairs' models (default 200)
  --extra-compose <f>  one more Compose override file (for a trial run on the small benchmark copy, see docs/testing.md)
  --project <name>     Compose project (default tm-throughput); --api-port and --web-port set its host ports
  --out <dir>          where the results go (default docs/evidence/ms4-throughput)
A job's time is from its creation to its end, read from the job record. Peak memory is the container's cgroup
memory.peak, read after the job, from containers that are new for each worker count. Job polling stops after 60 minutes;
failed polls are retried and counted in results.tsv.
EOF2
}

ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

FILE="" MAPPING="" WORKERS="1" CHUNK_ROWS=2000 COMPARE=false WARMUP_ROWS=200 EXTRA_COMPOSE=""
PROJECT=tm-throughput API_PORT=9106 WEB_PORT=3106 OUT=docs/evidence/ms4-throughput
while [ "$#" -gt 0 ]; do
    case "$1" in
        -h | --help) usage; exit 0 ;;
        --file) FILE="$2"; shift 2 ;;
        --mapping) MAPPING="$2"; shift 2 ;;
        --workers) WORKERS="$2"; shift 2 ;;
        --chunk-rows) CHUNK_ROWS="$2"; shift 2 ;;
        --compare) COMPARE=true; shift ;;
        --warmup-rows) WARMUP_ROWS="$2"; shift 2 ;;
        --extra-compose) EXTRA_COMPOSE="$2"; shift 2 ;;
        --project) PROJECT="$2"; shift 2 ;;
        --api-port) API_PORT="$2"; shift 2 ;;
        --web-port) WEB_PORT="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        *) usage; exit 2 ;;
    esac
done
if [ -z "$FILE" ] || [ -z "$MAPPING" ]; then usage; exit 2; fi
case "$WORKERS" in '' | *[!0-9\ ]*) usage; exit 2 ;; esac
mkdir -p "$OUT"

export COMPOSE_PROJECT_NAME="$PROJECT" TM_API_PORT="$API_PORT" TM_WEB_PORT="$WEB_PORT"
WORK="$(mktemp -d)"
OVERRIDE="$WORK/chunk-rows.yml"
printf 'services:\n  worker:\n    environment:\n      TM_CHUNK_ROWS: "${TM_CHUNK_ROWS:-2000}"\n' >"$OVERRIDE"
export COMPOSE_FILE="docker-compose.yml${EXTRA_COMPOSE:+:$EXTRA_COMPOSE}:$OVERRIDE"  # ours last, so TM_CHUNK_ROWS wins
API="http://localhost:$API_PORT"
JOB_IDS=()
cleanup() {
    docker compose --profile pipeline --profile matching down -v >&2 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

say() { echo "throughput: $*" >&2; }

# Start (or recreate) the workers with TM_CHUNK_ROWS=$1 and N=$2 of them, and wait until all N are listening.
start_workers() {
    local chunk_rows="$1" n="$2" tries=0 listening
    TM_CHUNK_ROWS="$chunk_rows" docker compose up -d --no-deps --force-recreate --scale worker="$n" worker >&2
    while true; do
        listening=0
        for id in $(docker compose ps -q worker); do
            if docker logs "$id" 2>&1 | grep -q "listening on"; then listening=$((listening + 1)); fi
        done
        if [ "$listening" -ge "$n" ]; then break; fi
        tries=$((tries + 1))
        if [ "$tries" -ge 60 ]; then echo "throughput: $n workers did not start" >&2; return 1; fi
        sleep 2
    done
}

# Submit the upload ($1) with the job spec; print the job's id.
submit() {
    local csv="$1" spec response code
    spec="$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$MAPPING")"
    response="$(curl -sS -w '\n%{http_code}' -F "file=@$csv;type=text/csv" --form-string "spec=$spec" \
        -H "Idempotency-Key: tp-$(date +%s)-$RANDOM-$RANDOM" "$API/api/jobs/batch")"
    code="${response##*$'\n'}"
    if [ "$code" != 201 ]; then echo "throughput: the job was refused ($code): ${response%$'\n'*}" >&2; return 1; fi
    python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["job_id"])' <<<"${response%$'\n'*}"
}

# Wait for a job to finish; print its final record as JSON. Says how it goes every 30 s.
wait_job() {
    local job="$1" record response code state started=$SECONDS waited=0 poll_failures=0 last_reported=0
    while [ "$waited" -lt 3600 ]; do
        response="$(curl -sS --connect-timeout 5 --max-time 10 -w '\n%{http_code}' "$API/api/jobs/$job" 2>/dev/null || true)"
        code="${response##*$'\n'}"
        record="${response%$'\n'*}"
        if [[ ! "$code" =~ ^2[0-9]{2}$ ]]; then
            poll_failures=$((poll_failures + 1))
            waited=$((SECONDS - started))
            if [ "$((waited - last_reported))" -ge 30 ]; then
                say "job $job: API poll failed with HTTP ${code:-000}; failed polls=$poll_failures, ${waited}s"
                last_reported="$waited"
            fi
            sleep 5
            continue
        fi
        if ! state="$(python3 -c 'import json,sys; j=json.loads(sys.stdin.read()); print(j["state"], j["stage"], j["chunks"]["succeeded"], j["chunks"]["total"])' <<<"$record" 2>/dev/null)"; then
            echo "throughput: job $job returned an invalid status response" >&2
            return 1
        fi
        case "$state" in
            succeeded* | failed*)
                printf '%s\n' "$record" | python3 -c 'import json,sys; j=json.load(sys.stdin); j["api_poll_failures"]=int(sys.argv[1]); print(json.dumps(j))' "$poll_failures"
                return 0 ;;
        esac
        waited=$((SECONDS - started))
        if [ "$((waited - last_reported))" -ge 30 ]; then
            say "job $job: $state (state stage chunks-done chunks-total), failed polls=$poll_failures, ${waited}s"
            last_reported="$waited"
        fi
        sleep 5
    done
    say "job $job did not finish within 3600s; failed polls=$poll_failures"
    return 1
}

# The largest memory.peak (bytes) among the running workers.
worker_peak() {
    local peak=0 value id
    for id in $(docker compose ps -q worker); do
        value="$(docker exec "$id" cat /sys/fs/cgroup/memory.peak 2>/dev/null || docker exec "$id" cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes 2>/dev/null || echo 0)"
        if [ "$value" -gt "$peak" ]; then peak="$value"; fi
    done
    echo "$peak"
}

say "machine: $(nproc) CPUs; $(free -g | awk '/^Mem:/{print $2" GB, "$7" GB available"}'); Docker $(docker info --format '{{.MemTotal}}' | awk '{printf "%.1f GiB", $1/1073741824}')"
docker compose build api worker >&2
docker compose up -d redis api >&2
tries=0
until curl -fsS "$API/api/health" >/dev/null 2>&1; do
    tries=$((tries + 1)); if [ "$tries" -ge 60 ]; then echo "throughput: the API did not start" >&2; exit 1; fi; sleep 2
done

# Warm-up: a small job trains and saves the benchmark pairs' models (not timed).
python3 - "$FILE" "$WORK/warmup.csv" "$WARMUP_ROWS" <<'EOF'
import csv, sys
src, dst, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
with open(src, newline="", encoding="utf-8") as f, open(dst, "w", newline="", encoding="utf-8") as out:
    reader, writer = csv.reader(f), csv.writer(out, lineterminator="\n")
    for i, row in enumerate(reader):
        if i > count:
            break
        writer.writerow(row)
EOF
start_workers "$CHUNK_ROWS" 1
say "warm-up job (not timed)"
warm="$(submit "$WORK/warmup.csv")"
JOB_IDS+=("$warm")
python3 -c 'import json,sys; j=json.loads(sys.stdin.read()); sys.exit(0 if j["state"]=="succeeded" else "warm-up failed: %s" % j.get("error"))' <<<"$(wait_job "$warm")"

RESULTS="$OUT/results.tsv"
printf 'workers\tchunk_rows\tchunks\trows\tminutes\trows_per_min\tpeak_worker_mib\tjob_id\tapi_poll_failures\tstate\n' >"$RESULTS"

measure() {  # <workers> <chunk rows>
    local n="$1" rows="$2" job record
    start_workers "$rows" "$n"
    say "timed job: $n worker(s), chunk rows $rows"
    job="$(submit "$FILE")"
    JOB_IDS+=("$job")
    record="$(wait_job "$job")"
    python3 - "$record" "$n" "$rows" "$(worker_peak)" "$job" >>"$RESULTS" <<'EOF'
import json, sys
from datetime import datetime
job, n, rows, peak, job_id = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
t = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
minutes = ((t(job["finished_at"]) - t(job["created_at"])).total_seconds() / 60) if job["finished_at"] else float("nan")
per_min = job["n_rows"] / minutes if minutes == minutes and minutes > 0 else float("nan")
print("\t".join([n, rows, str(job["chunks"]["total"]), str(job["n_rows"]), f"{minutes:.1f}", f"{per_min:.0f}", f"{peak / 1048576:.0f}", job_id, str(job["api_poll_failures"]), job["state"]]))
EOF
    tail -n 1 "$RESULTS" >&2
}

FIRST_JOB=""
for n in $WORKERS; do
    measure "$n" "$CHUNK_ROWS"
    if [ -z "$FIRST_JOB" ]; then FIRST_JOB="${JOB_IDS[-1]}"; fi
done

if [ "$COMPARE" = true ]; then
    measure 1 20000
    ONE_CHUNK="${JOB_IDS[-1]}"
    # The worker's own jobs folder, whichever volume it is on.
    for job in "$FIRST_JOB" "$ONE_CHUNK"; do
        docker compose exec -T worker sh -c "cat \"\$TM_JOBS_DIR/$job/matching/membership.csv\"" >"$WORK/membership-$job.csv"
    done
    python3 - "$WORK/membership-$FIRST_JOB.csv" "$WORK/membership-$ONE_CHUNK.csv" >"$OUT/compare.txt" <<'EOF'
import csv, sys

def clusters(path):
    """record -> the set of records in its cluster (cluster IDs differ between runs, the groups should not)."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    record_col = next(c for c in rows[0] if c in ("record_id", "record", "id"))
    cluster_col = next(c for c in rows[0] if c.startswith("cluster"))
    groups = {}
    for row in rows:
        groups.setdefault(row[cluster_col], set()).add(row[record_col])
    return {row[record_col]: frozenset(groups[row[cluster_col]]) for row in rows}

a, b = clusters(sys.argv[1]), clusters(sys.argv[2])
only_a, only_b = a.keys() - b.keys(), b.keys() - a.keys()
differ = sum(1 for r in a.keys() & b.keys() if a[r] != b[r])
print(f"records in the chunked run: {len(a)}")
print(f"records in the one-chunk run: {len(b)}")
print(f"records in one run only: {len(only_a) + len(only_b)}")
print(f"records whose cluster differs: {differ}")
print(f"share of records whose cluster differs: {differ / max(len(a), 1):.2%}")
EOF
    cat "$OUT/compare.txt" >&2
fi
say "results: $RESULTS"
say "jobs (their folders are in the worker's TM_JOBS_DIR, data/jobs by default): ${JOB_IDS[*]}"
