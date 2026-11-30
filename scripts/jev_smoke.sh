#!/bin/bash
# One live Jev call (one `choice`, one `noul`) to confirm the model name and the reply shape. It costs under $0.01.
# Run it by hand, once, only after the key, the data and the budget are approved (docs/jev.md). It never runs in CI.
# The key comes from OPENROUTER_API_KEY or the repo's git-ignored .env. It is never printed and never on a command line.
# Usage: scripts/jev_smoke.sh      Needs curl and python3.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh jev_smoke.sh`
set -eo pipefail

# Prints what to record in docs/shared_formats/jev/README.md. Args: the reply file, the expected model, the HTTP status.
summarize() {
    python3 - "$1" "$2" "$3" <<'PY'
import json, re, sys

path, expected, status = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
try:
    reply = json.loads(text)
except ValueError:
    print(f"HTTP {status}: the reply is not JSON")
    sys.exit(1)
if status != "200":
    message = (reply.get("error") or {}).get("message", "") if isinstance(reply, dict) else ""
    print(f"HTTP {status}: {re.sub(r'sk-[A-Za-z0-9_-]{8,}', '***', str(message))[:200]}")
    sys.exit(1)
usage = reply.get("usage") or {}
print(f"model in the reply : {reply.get('model')}  (expected {expected}: {'same' if reply.get('model') == expected else 'DIFFERENT'})")
print(f"input tokens       : {usage.get('input_tokens')}")
print(f"output tokens      : {usage.get('output_tokens')}")
print(f"usage.cost (USD)   : {usage.get('cost')}")
for name, answer in (reply.get("answers") or {}).items():
    print(f"answer {name:<10}: {json.dumps(answer)}")
print("reply keys         :", sorted(reply))
PY
}

# Warns when the base URL is http:// for a host that is not this machine: the key would travel unencrypted.
warn_if_plain_http() {
    case "$1" in
        http://127.0.0.1 | http://127.0.0.1[:/]* | http://localhost | http://localhost[:/]* | "http://[::1]"*) ;;
        http://*) echo "jev_smoke: TM_JEV_BASE_URL uses http:// for a host that is not this machine, so the API key is sent unencrypted" >&2 ;;
    esac
}

# True when the key is one run of printable characters: a space, CR or LF would break the header (or add one).
key_is_clean() {
    (export LC_ALL=C; [[ $1 =~ ^[[:graph:]]+$ ]])
}

main() {
    local root base model expected key work status
    root="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
    base="${TM_JEV_BASE_URL:-https://openrouter.ai/api/alpha}"
    model="${TM_JEV_MODEL:-typesafe/jev-1.13}"
    expected="${TM_JEV_RESPONSE_MODEL:-typesafe/jev-1.13-20260917}"
    key="${OPENROUTER_API_KEY:-}"
    if [ -z "$key" ] && [ -f "$root/.env" ]; then
        key="$(sed -n 's/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}OPENROUTER_API_KEY=//p' "$root/.env" | tail -n 1 | tr -d '\r"'"'")"
    fi
    if [ -z "$key" ]; then
        echo "OPENROUTER_API_KEY is not set: put it in the repo's .env" >&2
        exit 4
    fi
    if ! key_is_clean "$key"; then
        echo "OPENROUTER_API_KEY has spaces or control characters inside it" >&2
        exit 4
    fi
    warn_if_plain_http "$base"
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    # The shared example request, with the model we mean to use.
    python3 - "$root/docs/shared_formats/jev/decision_request.example.json" "$model" "$work/request.json" <<'PY'
import json, sys

source, model, target = sys.argv[1:4]
request = json.load(open(source, encoding="utf-8"))
request["model"] = model
json.dump(request, open(target, "w", encoding="utf-8"))
PY
    echo "POST ${base%/}/decisions with model $model (one choice, one noul)" >&2
    # printf is a shell builtin and curl reads the header from stdin, so the key is on no command line.
    status="$(printf 'Authorization: Bearer %s\n' "$key" | curl -sS --max-time 60 -o "$work/reply.json" \
        -w '%{http_code} %{time_total}s' -H @- -H 'Content-Type: application/json' \
        --data @"$work/request.json" "${base%/}/decisions")" || { echo "curl failed" >&2; exit 5; }
    echo "HTTP ${status% *}, ${status#* } round trip" >&2
    summarize "$work/reply.json" "$expected" "${status% *}" || exit 5
    echo >&2
    echo "Record the date, the model in the reply, the tokens and the cost in docs/shared_formats/jev/README.md." >&2
}

# Run main only when the script is run, not when it is sourced (so the summary can be checked on its own).
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
