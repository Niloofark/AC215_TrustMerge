#!/bin/bash
# Signs gcloud in with the mounted key (when there is one), then runs the arguments as a command, or opens a
# shell. Unlike the course's entrypoint it runs arguments, because scripts/check.sh and scripts/deploy.sh run
# commands through docker-shell.sh.
set -e
source /.venv/bin/activate

if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -r "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    # gcloud prints why it failed (unreadable file, revoked key, ...) without printing the key itself.
    # In GitHub Actions the file is a workload identity configuration (no key), which takes `auth login --cred-file`
    if grep -q '"external_account"' "$GOOGLE_APPLICATION_CREDENTIALS"; then
        gcloud auth login --cred-file "$GOOGLE_APPLICATION_CREDENTIALS" --quiet >&2
    else
        gcloud auth activate-service-account --key-file "$GOOGLE_APPLICATION_CREDENTIALS" --quiet >&2
    fi
    gcloud config set project "$GCP_PROJECT" --quiet >/dev/null 2>&1
fi

if [ "$#" -gt 0 ]; then
    exec "$@"
fi
echo "TrustMerge ML workflow | $(python --version) | project $GCP_PROJECT | images tagged ${IMAGE_TAG:-<unset>}" >&2
exec /bin/bash
