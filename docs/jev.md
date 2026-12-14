# Jev

Jev is a decision model (`typesafe/jev-1.13`, reached through OpenRouter). It does not write text. We give it a
state and named questions, and it answers each question with a probability. TrustMerge uses it in two places.

**Live Jev use is approved for submitted company records and MaDI-Bench records.** Automated tests use a dummy key and a local service. A live check verified the provider with a fictional company. [Smoke check](shared_formats/jev/README.md#live-smoke-result)

## What Jev is asked

- **Fusion** (`fusion-run --method jev`). Public uploads send one request per matched group containing an uploaded record. That request includes every benchmark record in the group. Benchmark-only groups keep the tuned pick with zero Jev confidence. A standalone benchmark evaluation can ask about every company. For each attribute Jev answers one question:
  - a `choice` question when the company's records give two or more different values ("Which value is the
    company's founding year? If none of them is correct, choose none."). Besides one option per value, it always
    offers `none` ("None of these values is correct");
  - a `noul` (yes or no) question when they all give the same value (`Is "Acme Corp" the company's name (without
    legal suffixes such as Inc, Ltd, AG or PLC)?`).

  The request asks Jev to judge each value as of about 2016, when the sources were published, and to give names
  without legal suffixes, as the benchmark's gold does. Jev's probability becomes the confidence of the value.
  `none` is never a value: when Jev prefers it, the value is still the most probable source value, and the
  probability that went to `none` keeps its confidence low, so it goes to review. If Jev gives no source value any
  probability, the value is the tuned rules' pick with confidence 0.0, and its reason says Jev judged none correct.
  The tuned rules still make the pick inside the option Jev prefers, so a fused value is always a value a source
  gave. For `keypeople` the value is the tuned rule's value, usually a union of the sources' lists, and Jev only
  answers whether it is right.
- **Matching** (`python jev_match.py`). One request per upload record. For each of its candidates (at most 5 per
  benchmark source) Jev answers a `noul` question: "Is candidate k1 the same company as the record?" Candidates are
  the pairs whose names share a word. They are ordered by Splink's probability, then shared name words, then
  record ID. Matching's `merge` stage turns Jev's pairs into links. A question Jev does not answer makes no link.

## MS5: when Jev's answer is used, and a general LLM on the same questions

- **The MS5 rules** ([decision 34](decisions.md), [how they were chosen](evidence/ms5-jev/README.md)). Jev's pick
  replaces the tuned rules' value only for city, founded and industry. A value keeps Jev's probability as its
  confidence only where Jev and the tuned rules chose the same value; where they disagree, or Jev gave no usable
  answer, the value's candidate scores are set to 0, so its confidence is 0 in fusion and in the app, and it goes to
  review with the reason "Jev and the tuned rules chose different values". `fusion-run --method jev --jev-raw` keeps
  the MS4 behaviour (Jev picks every value; its probability is always the confidence) for comparison.
- **A general LLM** ([decision 37](decisions.md)). `fusion-run --method jev --llm claude` sends each of Jev's requests
  to Claude (`claude-sonnet-5-5` by default, `TM_LLM_MODEL` to change it; effort low, no temperature, which Sonnet
  5.5 refuses) and reads its JSON answer with the same code, so the questions, the cache, the retries and the spend
  cap are Jev's. The key is `ANTHROPIC_API_KEY` in the repo's git-ignored `.env`; it is sent only as `x-api-key` and
  never written to the cache, which keeps Claude's text with each answer (`data/jev/llm-claude-v2-cache.jsonl`).
  Claude states its confidence in its answer, while Jev's probabilities come from its model. Its values are labelled
  `llm:claude-sonnet-5-5`. Terminal runs only; the app and the worker never call it.
- **The final test split.** `--split test --final --from-run <a validation run of the same model and --jev-raw>`
  uses the threshold frozen on that run (pass `--tolerance 0.05`; the default is 1%), and refuses a validation run of
  another model. Results: [MS5 final comparison](evidence/ms5-final/README.md).

## What nobody may do with it

- **Nothing is accepted on a Jev score.** A Jev fusion run writes `threshold: null` in `run.json`, so the app
  accepts nothing by default and every value goes to review. Jev's scores stop below 1.0, because the app's
  accept-nothing setting is 1.0. A threshold needs validation first (MS5).
- **The test set stays untouched.** `--method jev` refuses `--split test`.
- **The matching cutoff is provisional.** Merge links Jev's pairs at or above 0.5 until a cutoff is chosen on
  validation (MS5).

## The data rule

On 2 December 2026, Farzin approved sending real company uploads and MaDI-Bench records to Jev through OpenRouter for matching and fusion. This covers typed companies, CSV files and validation runs. [Decision 33](decisions.md)

- Record IDs and cluster IDs are never sent. Forbes and DBpedia IDs contain the company name.
- The matching request shows no source names, and only the target attributes (`name`, `founded`, `country`, `city`, `industry`, `assets`, `revenue`, `keypeople`) of each record. Any other column of an upload stays local. The fusion request shows each record's source name and date and its target attributes.
- The optional **Jev demo** uses its own fictional company and benchmark. CI uses a local service so automated checks produce the same answers without a provider charge.

## The limits

| Limit | Where it is enforced |
|---|---|
| Provider spending limit on the key | The provider reported US$10 on 1 December 2026. Recheck the key before enabling a worker; this amount applies across all calls using it. |
| US$0.25 per public job, US$1.00 by default in Compose | `TM_JEV_MAX_USD_PER_RUN` can lower the cap. Matching gets 40% across its chunks and fusion gets 60%. |
| `--max-usd` (matching), `--jev-max-usd` (fusion) | One command's spend. Terminal use defaults to $1.00 |
| 2,000 rows per Jev job | `TM_JEV_MAX_ROWS`, checked by the API before a job starts |

The clients add up `usage.cost` from each reply. Calls already in flight can overshoot a little, so a command stops
before sending a request when its estimate is over the cap, stops new calls once the cap is reached, and exits 3 if
its spend ends at or over the cap. Answers already received stay in the cache, so a rerun with a bigger cap pays
only for what is new.

The synthetic smoke request used 564 input tokens and 49 output tokens. Actual job costs depend on the records and questions.

The public form uses the US$0.25 ceiling for its estimates. A worker configured with a lower cap can stop sooner.

We ran three CSVs drawn from the packaged MaDI-Bench companies through the public worker with a local provider. The matching test double linked exact company names. These are the worker's estimates for the actual requests at US$0.042 per million input tokens. The estimates exclude output tokens. The spending check uses the full charge OpenRouter returns. The offline runs incurred no provider charge.

| CSV rows | Matching estimate | Fusion estimate | Offline worker time |
|---:|---:|---:|---:|
| 100 | US$0.002600 | US$0.002017 | 37.6 s |
| 500 | US$0.013401 | US$0.009839 | 38.4 s |
| 2,000 | US$0.051275 | US$0.034821 | 63.8 s |

Before submission, the form uses the CSV byte count and row count to estimate cost. It allows 3,000 bytes per row for matching and 2,000 for fusion, rounded up from these trials. It adds the whole file once for matching and twice for fusion, where a value can appear in both the records and the questions. It uses the worker's estimate of four bytes per token. If either stage is over its US$0.10 or US$0.15 share, the form shows the estimates and starts with Splink and tuned rules. Users can still select Jev within the row limit. The worker checks the actual requests and the provider's reported charges.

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
3. To use Jev with your local benchmark and uploads, set `TM_JEV_ENABLED=true` in `.env` next to the key. Compose passes both to the worker only, and
   Jev counts as available only when both are set.
4. For a small validation trial, `fusion-run --method jev --limit 100 ...` sends at most 100 new requests
   and keeps the tuned value, with confidence 0.0, for the other companies.

The deployed Cloud Run API never gets the key. In the app, Jev runs in the local worker or a configured Cloud Run worker. The [workload guide](../infra/cloud-run/workloads/README.md) explains how to select the Secret Manager version. From a terminal,
`containers/fusion/docker-shell.sh` passes the key from `.env` into the fusion container for `fusion-run --method jev`
trials.

The public form opens on **One company** when the worker has a Jev secret version.
That form and CSVs up to 2,000 rows within the estimated budget start with Jev for both stages. Users can
choose Splink for matching or tuned rules for fusion. Larger CSVs start with both
of those alternatives. The **Jev demo** tab opens the fictional example. [Public jobs runbook](../infra/cloud-run/public-jobs/README.md)

## Running it from a terminal

```bash
# Set these paths to a prepared benchmark, job and rules inside the dev shell.
: "${BENCH:?benchmark path}" "${JOB:?prepared job path}" "${TUNED_RUN:?path to frozen rules}"
fusion-run --method jev --split none --clusters pipeline --from-run "$TUNED_RUN" \
    --bench "$BENCH" --normalized-dir "$JOB/normalized" \
    --membership "$JOB/matching/membership.csv" --pairs "$JOB/matching/pairs.csv" \
    --limit 100 --jev-max-usd 0.60 --jev-cache "$JOB/jev/fusion-cache.jsonl"

# Use the source name from this job's spec.
python jev_match.py --chunk-dir "$JOB/chunks/000" --added-source acme --max-usd 0.10 \
    --cache "$JOB/jev/matching-cache-000.jsonl"
```

`--from-run` supplies the tuned rules only. A Jev run never reads its thresholds, and `threshold` is always `null`.
