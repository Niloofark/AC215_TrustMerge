#!/bin/bash
# Signs gcloud in with the mounted key (when there is one), then runs the arguments as a command, or opens a
# shell. Unlike the course's entrypoint it runs arguments, because scripts/check.sh and scripts/deploy.sh run
# commands through docker-shell.sh.
set -e
source /.venv/bin/activate

if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -r "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    # gcloud prints why it failed (unreadable file, revoked key, ...) without printing the key itself
    gcloud auth activate-service-account --key-file "$GOOGLE_APPLICATION_CREDENTIALS" --quiet >&2
    gcloud config set project "$GCP_PROJECT" --quiet >/dev/null 2>&1
fi

if [ "$#" -gt 0 ]; then
    exec "$@"
fi
echo "TrustMerge ML workflow | $(python --version) | project $GCP_PROJECT | images tagged ${IMAGE_TAG:-<unset>}" >&2
exec /bin/bash
