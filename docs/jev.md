# Jev

Jev is a decision model (`typesafe/jev-1.13`, reached through OpenRouter). It does not write text. We give it a
state and named questions, and it answers each question with a probability. TrustMerge uses it in two places.

**Live Jev use is approved for [eligible demo records](#the-data-rule).** The [synthetic smoke check](shared_formats/jev/README.md#live-smoke-result) passed. Automated tests use a dummy key and a local service.

## What Jev is asked

- **Fusion** (`fusion-run --method jev`). One request per company. For each attribute Jev answers one question:
  - a `choice` question when the company's records give two or more different values ("Which value is the
    company's founding year?");
  - a `noul` (yes or no) question when they all give the same value (`Is "Acme Corp" the company's legal name?`).

  Jev's probability becomes the confidence of the value. The tuned rules still make the pick inside the option Jev
  prefers, so a fused value is always a value a source gave. For `keypeople` the value is the tuned rule's value,
  usually a union of the sources' lists, and Jev only answers whether it is right.
- **Matching** (`python jev_match.py`). One request per upload record. For each of its candidates (at most 5 per
  benchmark source) Jev answers a `noul` question: "Is candidate k1 the same company as the record?" Candidates are
  the pairs whose names share a word. They are ordered by Splink's probability, then shared name words, then
  record ID. Matching's `merge` stage turns Jev's pairs into links. A question Jev does not answer makes no link.

## What nobody may do with it

- **Nothing is accepted on a Jev score.** A Jev fusion run writes `threshold: null` in `run.json`, so the app
  accepts nothing by default and every value goes to review. Jev's scores stop below 1.0, because the app's
  accept-nothing setting is 1.0. A threshold needs validation first (MS5).
- **The test set stays untouched.** `--method jev` refuses `--split test`.
- **The matching cutoff is provisional.** Merge links Jev's pairs at or above 0.5 until a cutoff is chosen on
  validation (MS5).

## The data rule

During MS4, every upload and benchmark record sent to live Jev must be synthetic. This applies to terminal trials, local Compose and the cloud demo.

- Record IDs and cluster IDs are never sent. Forbes and DBpedia IDs contain the company name.
- The matching request shows no source names, and only the target attributes (`name`, `founded`, `country`, `city`, `industry`, `assets`, `revenue`, `keypeople`) of each record. Any other column of an upload stays local. The fusion request shows each record's source name and date and its target attributes.
- OpenRouter's Jev endpoint (`/api/alpha/decisions`) is alpha, and the model page states no retention policy.
  The smoke check used synthetic records. Source-by-source permission to send MaDI-Bench records to OpenRouter has not been verified here. Use synthetic uploads **and synthetic benchmark records** for any live call until permissions for the relevant sources are documented: matching sends benchmark candidates and fusion sends cluster members.

## The limits

| Limit | Where it is enforced |
|---|---|
| Provider spending limit on the key | The provider reported US$10 on 1 December 2026. Recheck the key before enabling a worker; this amount applies across all calls using it. |
| $1.00 per app run | Our code. `TM_JEV_MAX_USD_PER_RUN`: matching gets 40%, split evenly across chunks, and fusion gets 60% |
| `--max-usd` (matching), `--jev-max-usd` (fusion) | One command's spend. Terminal use defaults to $1.00 |
| 2,000 rows per Jev job | `TM_JEV_MAX_ROWS`, checked by the API before a job starts |

The clients add up `usage.cost` from each reply. Calls already in flight can overshoot a little, so a command stops
before sending a request when its estimate is over the cap, stops new calls once the cap is reached, and exits 3 if
its spend ends at or over the cap. Answers already received stay in the cache, so a rerun with a bigger cap pays
only for what is new.

The synthetic smoke request used 564 input tokens and 49 output tokens. Actual job costs depend on the records and questions.

## Exit codes

Both commands print the reason on stderr and write no output file.

| Code | Meaning |
|---|---|
| 0 | Done |
| 2 | Matching only: a file the command needs is missing |
| 3 | The budget is used up |
| 4 | `OPENROUTER_API_KEY` is not set, or has a space or a control character inside it (the message never shows the key) |
| 5 | The provider failed after 6 retries, sent a reply we refuse (wrong model, no `usage.cost`), or the cache cannot be read or written, or is a folder. Both commands check the cache before the first paid call, and stop at once if a save fails |

## Settings

| Setting | Meaning | Default |
|---|---|---|
| `OPENROUTER_API_KEY` | The key. The clients read it from the environment only: never a flag, a file, a cache line or a log line. `containers/fusion/docker-shell.sh` sets it in the container from the repo's git-ignored `.env` | none |
| `TM_JEV_BASE_URL` | Base URL. The clients POST to `${TM_JEV_BASE_URL}/decisions`. An `http://` URL for any host but this machine prints a warning, because the key would travel unencrypted | `https://openrouter.ai/api/alpha` |
| `TM_JEV_MODEL` | The model we send | `typesafe/jev-1.13` |
| `TM_JEV_RESPONSE_MODEL` | The only model a reply may name | `typesafe/jev-1.13-20260917` |
| `TM_JEV_CACHE_DIR` | Folder of the shared fusion cache `fusion-cache.jsonl` | `/data/jev` |

## The cache

Each answer is one line of a JSON Lines file, keyed by the sha256 of the request. A rerun asks only for requests it
has not answered. A line is written whole, under a file lock, so several jobs can share one file. A half-written
last line from a crash is skipped. Matching keeps one cache file per chunk, and fusion one shared file.

## Two copies of one client

`containers/fusion/src/fusion_engine/jev_client.py` and `containers/matching/jev_client.py` are the same file, byte
for byte. It uses only the standard library and imports nothing from its package. A test compares their sha256, so
change both together.

## Turning on live calls

1. Use an OpenRouter key with the approved demo spending limit and put `OPENROUTER_API_KEY=<key>` in the repo's
   git-ignored `.env`.
2. The [smoke result](shared_formats/jev/README.md#live-smoke-result) records the verified reply. Repeat `scripts/jev_smoke.sh` with the synthetic example when the model or endpoint changes, and compare the answer fields before enabling it.
3. For a local app using a prepared synthetic benchmark and synthetic uploads, set `TM_JEV_ENABLED=true` in `.env` next to the key. Compose passes both to the worker only, and
   Jev counts as available only when both are set.
4. Trial on a synthetic benchmark and synthetic job directory before a full run: `fusion-run --method jev --limit 100 ...` sends at most 100 new requests
   and keeps the tuned value, with confidence 0.0, for the other companies.

The deployed Cloud Run API never gets the key. In the app, Jev runs in the local worker or a configured Cloud Run worker. The [workload guide](../infra/cloud-run/workloads/README.md) explains how to select the Secret Manager version. From a terminal,
`containers/fusion/docker-shell.sh` passes the key from `.env` into the fusion container for `fusion-run --method jev`
trials.

The public on-demand app opens the Jev demo first when its Secret Manager version
is configured. The demo sends a fixed, fictional company and a generated
benchmark to Jev for matching and fusion. The regular CSV and single-company
forms use Splink and tuned fusion. The [public jobs runbook](../infra/cloud-run/public-jobs/README.md)
covers setup and rollback.

## Running it from a terminal

```bash
# Set these paths to a prepared, fully synthetic run inside the dev shell.
: "${SYNTHETIC_BENCH:?path to synthetic benchmark}" "${SYNTHETIC_JOB:?path to synthetic job}" "${TUNED_RUN:?path to frozen rules}"
fusion-run --method jev --split none --clusters pipeline --from-run "$TUNED_RUN" \
    --bench "$SYNTHETIC_BENCH" --normalized-dir "$SYNTHETIC_JOB/normalized" \
    --membership "$SYNTHETIC_JOB/matching/membership.csv" --pairs "$SYNTHETIC_JOB/matching/pairs.csv" \
    --limit 100 --jev-max-usd 0.60 --jev-cache "$SYNTHETIC_JOB/jev/fusion-cache.jsonl"

# Matching input for the synthetic upload and synthetic candidates.
python jev_match.py --chunk-dir "$SYNTHETIC_JOB/chunks/000" --added-source acme --max-usd 0.10 \
    --cache "$SYNTHETIC_JOB/jev/matching-cache-000.jsonl"
```

`--from-run` supplies the tuned rules only. A Jev run never reads its thresholds, and `threshold` is always `null`.
