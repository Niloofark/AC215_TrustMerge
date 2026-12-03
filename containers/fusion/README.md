# Fusion

Fuses the candidate values of each entity cluster with rule-based baselines and writes one fusion decision
(`accept`, `review` or `unresolved`) per value, with an agreement-based confidence or, from MS3, a calibrated one
from a trained model ([Calibrated confidence](#calibrated-confidence-ms3)) or from Jev ([Jev](#jev---method-jev)). Also produces the
accuracy-coverage curve, tolerance thresholds and error analysis on the MaDI-Bench gold.

## Inputs

| Path | Description |
|---|---|
| `/data/normalized/<source>.csv` | Prepared source tables (`record_id`, `source`, target attributes). Every CSV in the folder except `schema_mapping.csv` is a source: Forbes, DBpedia and FullContact first, then any other by name, such as a source the upload pipeline added |
| `/data/normalized/sources.json` | Source dates (optional; falls back to the benchmark metadata) |
| `/data/matching/membership.csv` | `record_id, source, cluster_id` (pipeline clusters only) |
| `/data/matching/pairs.csv` | `record_id_l, record_id_r, match_probability` (optional) |
| `/data/raw/madi/` | MaDI-Bench at commit `062058d` (gold, gold clusters, raw sources) |

## Outputs

One folder per run, `/data/runs/<run_id>/` (versioned with DVC as part of `data/runs`; see the root README, Data versioning), with `run_id = <YYYYMMDD-HHMM>_<method>_<split>_<clusters>` (`-2`, `-3`, ... is added if that folder already exists). The first five files are the API's run-folder format ([API README](../api/README.md)); the app ignores the rest.

| File | Description |
|---|---|
| `fused.csv` | `_id` + 8 target attributes, one row per cluster (MaDI-Bench submission format) |
| `candidates.csv` | One row per candidate value: `cluster_id, attribute, record_id, source, value, source_date, match_probability, raw_value, industry_mapping, weak, fusion_value`. For a weak (ambiguous) industry label, `value` is the label as the source wrote it and `fusion_value` the GICS industry fusion used |
| `membership.csv` | `record_id, source, cluster_id` of the clusters used |
| `scores.json` | Benchmark scores (`score_fusion`), keyed by split (gold splits only) |
| `run.json` | `run_id`, method, description, rules, versions (shown in the app); `threshold` and `tolerance`, the auto-accept threshold the decisions used, which the app uses as the run's default (`null` when none meets the tolerance: the decisions accept nothing, and so does the app by default); `model_version` for calibrated and Jev runs, and for Jev runs a `jev` block (model, requests, cached, cost, tokens, latency). A run made with `--added-source <name>` (the upload pipeline) also has `added_source`, `started_from` (`app` or `terminal`, from `--started-from`) `matching_pairs`: for each of matching's pairs with that source, its `mode` (trained or borrowed), `borrowed_from`, `cutoff`, `prior` and `training_pairs`, read from `metrics.json` next to the membership file; and `added_source_columns`: that source's columns and the attribute each was mapped to, from the `schema_mapping.csv` ingestion wrote next to the normalized sources (the app shows them). The description says the same in a sentence |
| `fusion_decisions.jsonl` | One decision per cluster and attribute ([schema](../../docs/shared_formats/fusion_decision.schema.json)) |
| `tuned_rules.json`, `rule_trials.csv` | Rule chosen per attribute, and every rule tried (tuned method) |
| `metrics.json`, `curve.csv`, `cells.csv`, `errors_by_attribute.csv` | Accuracy, thresholds, bootstrap intervals, error categories (gold splits only) |
| `run.log`, `manifest.json` | Log, code and data versions |

## Usage

```bash
uv sync
uv run fusion-run --method tuned --split validation --clusters gold \
    --bench ../../data/raw/madi --normalized-dir ../../data/normalized --out-root ../../data/runs
```

| Option | Values | Default |
|---|---|---|
| `--method` | `naive` (prefer Forbes, then DBpedia, then FullContact), `tuned` (best rule per attribute on validation), `calibrated` (tuned rules pick, the trained model gives the confidence), `jev` (Jev gives the confidence, see [Jev](#jev---method-jev)) | `tuned` |
| `--model` | Model folder from `fusion-train` (with `--method calibrated`) | |
| `--split` | `validation`, `test`, `none` (no gold) | `validation` |
| `--clusters` | `gold`, `pipeline` | `gold` |
| `--from-run` | Validation run to reuse rules and thresholds from (`jev`: the rules only) | |
| `--final` | Required with `--split test` | |
| `--tolerance` | Error tolerance for decisions: `0.01`, `0.02` or `0.05` | `0.01`; the model's (`0.05`) for `calibrated` |
| `--jev-max-usd` | `jev`: spend cap in USD | `1.0` |
| `--jev-upload-only` | With `--split none --added-source NAME`, ask Jev about all records in each company that includes the upload. Other companies keep their tuned values. | Off for standalone runs. On for public Jev uploads. |
| `--jev-cache` | `jev`: answer cache file | `$TM_JEV_CACHE_DIR/fusion-cache.jsonl` (`/data/jev`) |
| `--jev-workers` | `jev`: requests in flight | `4` |
| `--limit` | `jev`: send at most this many new requests (a trial run) | |
| `--industry-map` | `flagged`, `all`, `clear`, `none`: how industry labels are mapped to GICS ([details](src/fusion_engine/resources/README.md)) | `flagged` |

`--split test` runs only with `--final` and `--from-run <validation run>` (`--model` for `calibrated`; never for `jev`); `--split none` needs `--from-run` or `--model`.

## Calibrated confidence (MS3)

A logistic regression predicts, for every candidate value, the probability that it is correct. The tuned rules
still pick the value; the model gives its confidence, so accuracy stays the same and more values can be
auto-accepted at the same error.

```bash
uv run fusion-features --run ../../data/runs/<validation run> --bench ../../data/raw/madi   # features.csv
uv run fusion-train    --run ../../data/runs/<validation run>                               # <run>/model/
uv run fusion-run --method calibrated --model ../../data/runs/<validation run>/model --split validation \
    --clusters pipeline --bench ../../data/raw/madi --normalized-dir ../../data/normalized --out-root ../../data/runs
```

| Step | What |
|---|---|
| Features (`features.py`) | One row per candidate value: agreement counted by source, which sources cover the field, schema checks (CLDR, GICS, date and money ranges), money scale checks, ambiguous industry mapping, match probabilities, cluster size; label from the MaDI-Bench comparator |
| Model (`model.py`) | L2 logistic regression with one-hot source, attribute and source × attribute, plus each source's reliability per attribute computed on other companies; Platt calibration |
| Out-of-fold scores (`train.py`) | 5 folds split by company: every value is scored by a model that never saw its company. The threshold for each tolerance is then chosen on these validation scores, and the tuned rules were chosen on the same companies, so accuracy and auto-accept counts are validation results until the test run (MS5). ECE, Brier, reliability table, and auto-accepted values at 1%, 2% and 5% error (one-sided 95% upper bound) next to the MS2 agreement confidence |
| Output (`<run>/model/`) | `model.joblib`, `model.json` (thresholds frozen for each tolerance, version, input hashes), `tuned_rules.json`, `metrics.json`, `coefficients.csv`, out-of-fold predictions |
| Fusion run | `score` column in `candidates.csv` (the API uses it as the confidence), `confidence_type: calibrated` in `fusion_decisions.jsonl`, decisions at the frozen threshold |

Train on the clusters the model will be used on: a model trained on gold clusters never sees matching mistakes
and is overconfident on our matching's clusters. A validation run scored with a model trained on the same
companies is in-sample (`metrics.json` says so); the out-of-fold numbers are in the model folder's `metrics.json`.
An industry value backed only by ambiguously mapped labels (`weak`) gets confidence 0.0 and is never auto-accepted,
the same in training, in `fusion-run` and in the app.
`--model gbm` (shallow gradient boosting) is an ablation only.

`fusion-train --wandb` logs the run to Weights & Biases (`tracking.py`). Locally the key comes from the repo's
git-ignored `.env`. On Vertex AI, the training job of the Agent Platform training pipeline
(`containers/ml-workflow`) gets `WANDB_API_KEY_SECRET=projects/trustmerge/secrets/wandb-api-key/versions/latest`
instead of the key: `tracking.py` reads the secret's latest version when the run starts, as the job's service
account, so rotating the key needs no rebuild, and the key is never a job argument, a log line or part of the image.

## Jev (`--method jev`)

Jev is a decision model (`typesafe/jev-1.13` on OpenRouter). It answers one question per attribute of each cluster
and gives a probability for each answer. What it is asked, the data rule, the limits and how to turn on live calls
are in the [Jev guide](../../docs/jev.md). Live calls are approved for real company and MaDI-Bench records. The tests use a local service.

```bash
# inside ./docker-shell.sh the key comes from the repo's .env; otherwise export it
export OPENROUTER_API_KEY=...      # from the environment only, never a flag
uv run fusion-run --method jev --split none --clusters pipeline --from-run ../../data/runs/<tuned validation run> \
    --jev-max-usd 0.60 --jev-cache ../../data/jev/fusion-cache.jsonl --limit 100    # drop --limit for the full run
```

| Step | What |
|---|---|
| Questions | One request per cluster. For each attribute, a `choice` question when the records give two or more values, a `noul` (yes or no) question when they give one. `keypeople` is always one `noul` on the tuned rule's value. The request asks for values as of about 2016 and for names without legal suffixes, as the gold gives them |
| Options | Values that state the same fact (`values_agree`) form one option, at most 10 per question (the ones most sources back). A `choice` question also offers `none` ("None of these values is correct") |
| Pick | Jev picks an option. The tuned rule picks the value inside it, so a value is always one a source gave (`keypeople`: a union of the sources' lists). If the rule would make a new number, such as an average, the option's first value is used. If Jev picks `none`, the most probable value option is used instead, and its lower probability is its confidence. If Jev gives no value option any probability, the value is the tuned rules' pick with confidence 0.0, and its reason says Jev judged none of the values correct |
| Confidence | The probability of the picked option, from `candidates.csv`'s `score`. A vague (weak) industry label still counts for nothing, as in `calibrated` |
| Threshold | Always `null`: nothing is auto-accepted on a Jev score. Jev's scores stop at 0.9999, because the app's accept-nothing value is 1.0 |
| Rules | From `--from-run`, a validation run of method `tuned`, `calibrated` or `jev`. Its thresholds are never read. `--split test` is refused until MS5 |
| Cost | `run.json` and `metrics.json` get a `jev` block: `model`, `requests`, `cached`, `cost_usd`, `spent_usd` (new calls only), tokens and `latency_p50_s` / `latency_p95_s` |
| `--limit N` | A trial sends up to N new requests. On validation runs, Jev asks about graded clusters first. A cluster counts as graded when its anchor has at least one graded cell in the validation gold. Clusters that Jev skips keep the tuned value with confidence 0.0 and say so in their reason. The validation run's `jev` block adds `graded_clusters`, `graded_clusters_sent` (asked, new or from the cache) and `graded_clusters_answered` (every value got a Jev pick). Whenever `graded_clusters_answered` is below `graded_clusters`, the description says the accuracy figures mix Jev picks and tuned picks |

In a Jev matching run, `run.json`'s `matching_pairs` for the upload's pairs say `mode: "jev"` (Jev decided the links) and the description says so. Their `borrowed_from`, `prior` and `training_pairs` stay as matching wrote them: they describe the Splink model that still wrote `pairs.csv`, and `splink_mode` and `splink_cutoff` give Splink's own mode and cutoff.

Record IDs are never sent to Jev. Answers are cached on disk by request, so a rerun, or a second job, pays only for
new requests. Exit codes, written to stderr with no run folder left behind: 3 budget used up, 4 `OPENROUTER_API_KEY`
not set (or has spaces or control characters in it), 5 provider error after retries, or an answer cache that cannot be read or written, or is a folder (the run stops, because an answer that is paid for but not saved is lost).

## Prediction service (MS3)

`fusion-serve` puts a model folder from `fusion-train` behind a small HTTP API (FastAPI), with the same code as
`fusion-run --method calibrated`: the tuned rules pick the value, the model gives its confidence, and the frozen
threshold decides. The model folder is self-contained: `model.joblib`, `model.json`, `tuned_rules.json` and
`schema/` (the benchmark's value checks, which `fusion-train` copies from `--bench`). A folder without `schema/` is
refused at startup: the model was trained with those checks, and without them every value would count as valid.
`fusion-train --bench <folder>` stops if that folder has no benchmark; without `--bench` it tries `/data/raw/madi`
and only warns.

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `status`, `model_version`, `tolerance`, `threshold`, `schema` (the value checks are loaded) |
| `POST /predict` | `attribute` (one of the 8) and 1–50 `candidates`: `value`, `source`, optional `record_id` (default `req_<n>_<source>`), `match_probability` | `value` (chosen), `confidence`, `decision` (`accept`, `review`, `unresolved`), `threshold`, `reason`, `model_version`, and each candidate's `score` |
| `GET /metrics` | | Requests per route (paths no route serves are counted together as `unmatched`), decisions and their shares, `/predict` latency p50/p95, server errors, since the instance started |
| `GET /docs` | | Interactive OpenAPI documentation |

```bash
curl -s -X POST localhost:8080/predict -H 'Content-Type: application/json' -d '{"attribute": "country",
  "candidates": [{"value": "Germany", "source": "forbes"}, {"value": "Germany", "source": "dbpedia"}]}'
# {"attribute":"country","value":"Germany","confidence":0.99...,"decision":"accept","threshold":0.94...,...}
```

Run it locally (Docker, from the repo root), with a model folder trained by `fusion-train`:

```bash
docker build -t trustmerge-fusion containers/fusion
docker run --rm -p 8080:8080 -v "$PWD/data:/data:ro" -e TM_MODEL_DIR=/data/runs/<validation run>/model \
    trustmerge-fusion fusion-serve
```

| Setting | Meaning | Default |
|---|---|---|
| `TM_MODEL_DIR` | Model folder | `/models/current` |
| `TM_TOLERANCE` | `0.01`, `0.02` or `0.05`: which frozen threshold decides. Any other value stops the service at startup, so a bad setting fails the deploy instead of serving | the model's (`0.05`) |
| `TM_LOG_FORMAT` | `json`: one JSON object per log line (route, path, status, latency_ms, model_version, decision), which Cloud Logging parses; candidate values are never logged | text |
| `TM_ALLOW_NO_SCHEMA` | `1`: serve a model folder without `schema/` anyway (every value counts as valid; `/health` says `"schema": false`) | refuse |
| `PORT` | Port (Cloud Run sets it) | `8080` |

A value with confidence 0.0 (no candidate supports it, e.g. only ambiguous industry labels) is never accepted.
On Cloud Run the model folder is read from `gs://trustmerge-models/<model_version>/`, mounted read-only.

### Why naive uses Forbes > DBpedia > FullContact

- **Same order as the benchmark's anchor priority** (`ANCHOR_PRIORITY` in `_madi/fusion_gold.py`): gold records are keyed on the Forbes record when there is one.
- **Expected source quality:** Forbes is a curated list whose core content is the financials (assets, revenue), plus name, country and industry; DBpedia is extracted automatically from Wikipedia (broad but noisy); FullContact is narrower commercial data.
- **A naive baseline is not tuned:** the order is fixed in advance, so it stays a fair reference for `tuned` to beat.

Forbes has no `founded`, `city` or `keypeople`, so for those attributes naive is effectively DBpedia > FullContact. MaDI-Bench's own human fusion workflow (used for its silver standard) uses the opposite trust order (DBpedia > FullContact > Forbes). On validation (gold clusters, 100 companies), Forbes first is best for `name`, `assets` and `revenue`, and FullContact first is best for `city`.

## Borrowed clusters and error analysis

Until our matcher is ready, fusion can run on the clusters of a published pipeline, and the error analysis explains
every wrong validation value of P1, P3, P4 and our runs ([notebook](../../notebooks/fusion_error_analysis.ipynb)):

```bash
uv run fusion-clusters --from p1 --madi ../../data/raw/MaDI-Bench --normalized-dir ../../data/normalized \
    --out ../../data/matching/v0_p1/membership.csv            # or --from p4
uv run fusion-run --method tuned --split validation --clusters pipeline \
    --membership ../../data/matching/v0_p1/membership.csv --bench ../../data/raw/madi \
    --normalized-dir ../../data/normalized --out-root ../../data/runs
uv run fusion-errors --madi-full ../../data/raw/MaDI-Bench --bench ../../data/raw/madi \
    --ours "Ours, P1 clusters=../../data/runs/<run_id>" --out ../../data/analysis/errors_validation
uv sync --group analysis   # then run the notebook
```

`--madi-full` is a full MaDI-Bench clone (stored outputs of the published pipelines), not the input-only `data/raw/madi`.

## Notes on the numbers

- On a validation run, the rules and the thresholds are chosen on the same cells, so the validation error at a threshold is in-sample and somewhat optimistic. The test split reuses the rules and thresholds from a validation run (`--from-run`) and is run once (`--final`).
- Gold clusters come from the benchmark's own labels: the gold provenance plus the positive entity-matching labels of all splits. A few are wrong in the benchmark itself (for example, `kuwait-projects` includes a Google record through a wrong label), so these clusters show fusion with near-perfect matching, not a clean test of matching.

## Docker

```bash
./docker-shell.sh                                   # shell in /repo/containers/fusion, data/ at /data
./docker-shell.sh fusion-run --method naive         # run one command
./docker-shell.sh pytest -q                         # run the tests
```

With no arguments the container runs `fusion-run --method tuned --split validation --clusters gold`; the
script opens a shell instead. See [Develop inside a container](../../README.md#develop-inside-a-container).

## Tests

```bash
uv run pytest                                          # 2 benchmark tests skip
MADI_BENCH=/path/to/full/MaDI-Bench uv run pytest      # runs them too
```

The two benchmark tests need a full MaDI-Bench clone, with `madi_bench/evaluation` and `results/`; `data/raw/madi` holds only the input files, so it does not qualify. They look at `MADI_BENCH`, then `data/upstream/madi`, then `data/raw/MaDI-Bench`, and skip when none is a full clone (`tests/conftest.py`).

## Code

| Module | Purpose |
|---|---|
| `run_baseline.py` | CLI (`fusion-run`) |
| `candidates.py` | Builds the candidate table |
| `industry.py`, `resources/industry_to_gics.csv` | Industry labels mapped to GICS |
| `rules.py`, `baseline.py` | Conflict-resolution rules, naive and tuned baselines |
| `decision.py` | Fusion decision record and accept/review/unresolved logic |
| `features.py` | Features table for the confidence model (`fusion-features`) |
| `model.py` | Calibrated confidence model: folds by company, source reliability, logistic regression, Platt |
| `train.py` | Training and out-of-fold evaluation (`fusion-train`) |
| `calibrated.py` | The `calibrated` method: scores candidates and sets each decision's confidence |
| `jev_fusion.py` | The `jev` method: questions per cluster, Jev's answers as picks and scores |
| `jev_client.py` | Jev HTTP client with an on-disk cache, retries and a spend cap. Identical to `containers/matching/jev_client.py` |
| `serve.py` | Prediction service (`fusion-serve`): `/health`, `/predict`, `/metrics` |
| `agreement.py` | Confidence, accuracy-coverage curve, thresholds, bootstrap |
| `error_analysis.py` | Error categories |
| `scoring.py` | Value comparison with the MaDI-Bench comparator |
| `benchmark_adapter.py` | Gold cells, gold clusters, raw tables |
| `clusters.py` | Clusters borrowed from P1 / P4 (`fusion-clusters`) |
| `error_report.py` | Error analysis of P1, P3, P4 and our runs (`fusion-errors`) |
| `_madi/` | MaDI-Bench evaluation code, copied unchanged from commit `062058d` |

Shared names and file formats: [docs/team_guide.md](../../docs/team_guide.md).
