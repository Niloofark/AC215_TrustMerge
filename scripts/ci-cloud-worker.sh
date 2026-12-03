#!/usr/bin/env bash
set -euo pipefail
gcs_id=
firestore_pid=
cleanup() {
    if [[ -n "$firestore_pid" ]]; then kill "$firestore_pid" >/dev/null 2>&1 || true; fi
    if [[ -n "$gcs_id" ]]; then docker stop "$gcs_id" >/dev/null 2>&1 || true; fi
    if [[ "$1" != 0 ]]; then tail -30 "$log"; fi
    rm -f "$log"
}
log=$(mktemp)
trap 'cleanup "$?"' EXIT
export FIRESTORE_EMULATOR_HOST=127.0.0.1:8085
export STORAGE_EMULATOR_HOST=http://127.0.0.1:4443
gcloud emulators firestore start --host-port="$FIRESTORE_EMULATOR_HOST" --project=demo-trustmerge > "$log" 2>&1 &
firestore_pid=$!
gcs_id=$(docker run -d --rm -p 127.0.0.1:4443:4443 fsouza/fake-gcs-server:1.52.3 \
    -scheme http -external-url "$STORAGE_EMULATOR_HOST")
for attempt in {1..30}; do
    if curl -fsS --max-time 1 "http://$FIRESTORE_EMULATOR_HOST" >/dev/null 2>&1 &&
       curl -fsS --max-time 1 "$STORAGE_EMULATOR_HOST/storage/v1/b" >/dev/null 2>&1; then break; fi
    sleep 1
done
curl -fsS --max-time 1 "http://$FIRESTORE_EMULATOR_HOST" >/dev/null
curl -fsS --max-time 1 "$STORAGE_EMULATOR_HOST/storage/v1/b" >/dev/null
docker run --rm -i --network host -e FIRESTORE_EMULATOR_HOST -e STORAGE_EMULATOR_HOST \
    --entrypoint python trustmerge-worker:latest - < scripts/ci_cloud_worker.py
