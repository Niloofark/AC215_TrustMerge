# MS2 evidence: one-command pipeline run

Two real runs of `just run`, the one-command pipeline in the root [README](../../../README.md#run-the-whole-pipeline): ingestion, then fusion, then the API and the review app on the new fusion run. A third run checks the failure path.

| | |
|---|---|
| Date | 2026-10-19, 17:40 to 17:45 UTC |
| Run ids | `20261019-1741_tuned_validation_gold` and `20261019-1742_tuned_validation_gold` (the rerun) |
| Clusters | **Gold clusters (oracle stand-in for matching)**: matching is not built yet, so fusion reads the benchmark's gold clusters |
| Split and method | MaDI-Bench Companies `base`, validation split (100 companies), tuned rules |
| Code | Branch `farzin-ms2-run` at `891ab9e`: `main` at `ea3c0b6` (PRs #8, #11, #12 and #14 merged) plus the commit that adds `just run`. Each run's `manifest.json` records this commit |
| Host | WSL2 Linux on x86_64, Docker 29.2.1, Docker Compose v5.0.2, just 1.59.0, DVC 3.67.1 |

## Commands

Run from the repository root, in this order:

```bash
time just run pipeline   # 17:40 UTC, failure check: matching output does not exist yet, so fusion fails
time just run            # 17:41 UTC -> 20261019-1741_tuned_validation_gold
time just run            # 17:42 UTC -> 20261019-1742_tuned_validation_gold, the rerun
```

[api-checks.txt](api-checks.txt) holds checks of the running stack at 17:45 UTC, each with its exact `curl` command. The API lists both new runs next to the bundled `p1_sample` and the imported `p1_stored`. The second run has 800 values: 118 auto-accepted at the default threshold 0.75, 581 to review, and 101 unresolved. http://localhost:3000 serves the app, and its nginx server proxies `/api` to the API. [compose-ps.txt](compose-ps.txt) and [docker-images.txt](docker-images.txt) hold the output of `docker compose --profile pipeline ps -a` and `docker image ls --format 'table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.CreatedSince}}\t{{.Size}}' 'trustmerge-*'` after the second run.

The two runs give identical results. `fused.csv`, `candidates.csv`, `membership.csv`, `cells.csv`, `curve.csv`, `rule_trials.csv`, `errors_by_attribute.csv` and `scores.json` are byte-identical. `metrics.json` and `tuned_rules.json` differ only in the run id, `fusion_decisions.jsonl` and `run.json` only in the run id and timestamps, and `manifest.json` also in the recorded commit (next paragraph). Ingestion rewrote `data/normalized` byte for byte (`git status` stayed clean).

The second run's manifest records the commit as `891ab9e…-dirty`. The only change in the working tree was `data/runs.dvc`, which the first run's `dvc add` had updated.

A first attempt at 17:39 UTC stopped while building the fusion image, because Docker could not resolve `ghcr.io` to fetch the pinned `uv` image. It was a transient DNS failure on the host, not a pipeline failure. The recipe restarted the app as designed, and the attempt is not kept.

## Per-stage timings

From each run's `stages.txt` (container start and finish times from `docker inspect`) and the `time` output at the end of each `just-run.txt`.

| Stage | Run 1 `…1741…` | Run 2 `…1742…` |
|---|---|---|
| Build the four images (`docker compose --profile pipeline build`, layers cached) | 2 s | 2 s |
| `ingestion`: container start to exit 0 | 13.3 s | 13.2 s |
| `fusion`: container start to exit 0 | 3.3 s | 3.3 s |
| `api`: container start until the web server starts, which waits for the API's health check (interval 10 s) | 10.7 s | 10.9 s |
| `docker compose --profile pipeline up -d` in total | 30 s | 30 s |
| `just run` wall clock, including log saving, the API check and `dvc add data/runs` | 33.1 s | 33.5 s |

The failure check rebuilt the API, fusion and frontend images, which took 30 s with the base images already pulled.

## Logs

[`logs/<run_id>/`](logs/) holds, for each run, what `just run` saved in `data/logs/<run_id>/`: `ingestion.log`, `fusion.log`, `api.log` and `frontend.log` (each stage's container log since the run started), `stages.txt`, and `compose-ps.txt`. `just-run.txt` is the console output of the recipe, including the image build and the `time` output. The files are small and committed whole; only trailing spaces were stripped.

| Folder | What it shows |
|---|---|
| [20261019-1741_tuned_validation_gold](logs/20261019-1741_tuned_validation_gold/) | Run 1 |
| [20261019-1742_tuned_validation_gold](logs/20261019-1742_tuned_validation_gold/) | Run 2, the rerun |
| [20261019-1740_tuned_validation_pipeline](logs/20261019-1740_tuned_validation_pipeline/) | `just run pipeline`. Fusion stops with `FileNotFoundError: /data/matching/membership.csv`. Compose only warns and still starts the API, so `just run` checks the exit code itself: it prints `fusion did not exit 0 (state: exited 1)`, removes the unfinished run folder, restarts the app, and exits 1 |

## Results

**Gold clusters (oracle stand-in for matching), validation split.** From [results/metrics.json](results/metrics.json) of run 2; run 1 is identical. The tuned rules are chosen on this same validation split, so these numbers are in-sample. The test split is to be run once, with rules and thresholds frozen from validation.

| Attribute | Rule chosen | Graded gold values | Accuracy |
|---|---|---|---|
| name | voting | 100 | 0.970 |
| founded | earliest | 72 | 0.958 |
| country | voting | 99 | 0.960 |
| city | prefer FullContact, then DBpedia, then Forbes | 60 | 0.767 |
| industry | voting | 100 | 0.730 |
| assets | prefer Forbes, then DBpedia, then FullContact | 86 | 0.884 |
| revenue | prefer Forbes, then DBpedia, then FullContact | 83 | 0.795 |
| keypeople | union | 14 | 1.000 |
| **All graded values** | | **614** | **0.873** (95 % CI 0.846 to 0.898) |

- The benchmark's own scorer gives the same overall accuracy, 0.873 (`official.overall_accuracy_all_gold`). The gold value is among the candidate values for 90.4 % of the graded cells (`oracle_ceiling`), which bounds what any choice rule can reach on these clusters.
- Error categories of the 614 graded values: 536 correct, 51 unrecoverable (the gold value is in no source record of the cluster, raw or normalized), 22 wrong candidate (among the candidates, but the rule chose another), 5 normalization (in a raw value only), 0 cluster errors (counted only for matching's clusters), 0 empty output.

### Confidence and the auto-accept threshold

Confidence is the smoothed share of sources that agree with the fused value, (agreeing sources + 1) / (sources with a value + 2), the formula the API uses too ([API README](../../../containers/api/README.md#how-confidence-works-in-ms2)). It separates the graded values as intended:

| Confidence | Meaning | Graded values | Correct |
|---|---|---|---|
| 0.80 | 3 of 3 sources agree | 46 | 100 % |
| 0.75 | 2 of 2 sources agree | 71 | 97.2 % |
| 0.67 | one source only | 196 | 84.7 % |
| 0.60 | 2 of 3 sources agree | 42 | 95.2 % |
| 0.50 | 1 of 2 sources agree | 228 | 85.1 % |
| 0.40 or less | Fewer than half the sources back the value: 1 of 3 names, an ambiguous industry label, or a key-people union no single source gives | 30 | 70.0 % |

One graded value has no candidate and no confidence. At the app's default threshold of 0.75, fusion's metrics count 117 auto-accepted values (19.1 % of the graded ones) with 2 errors (1.7 %, upper confidence bound 5.3 %): Westfield Group's industry and DISH Network's revenue, each given identically by two sources. At 0.80, 46 values (7.5 %) are accepted with no errors.

Two thresholds are at work, and they answer different questions:

- **The engine's own decision** (`fusion_decisions.jsonl`) uses the strict rule from the [team guide](../../team_guide.md): the lowest threshold whose one-sided 95 % upper bound (Clopper-Pearson) on the error of accepted values stays within the 1 % tolerance. With 46 values at the top level, even zero errors leave an upper bound of 6.3 %, so no threshold qualifies, at 1 %, 2 % or 5 %. The team guide expects this: with 100 validation records, 1 % needs about 300 accepted values without a mistake. The engine therefore records **accept 0, review 699**. On the point estimate alone, 1 % would give 0.80, and 2 % and 5 % would give 0.75.
- **The app** applies the reviewer's threshold slider, 0.75 by default, to the same confidence. This is what the screenshots and `api-checks.txt` show: **118 auto-accepted, 581 to review, 101 unresolved** (no source gives a value) of 800 values (100 companies × 8 attributes).

The app counts 118 where fusion counts 117 because of one value, Credit Agricole's name. The engine compares candidates by exact normalized text and sees two different names (confidence 0.50). The API groups candidates with MaDI-Bench's looser comparator, sees one name from two sources, and gives 0.75. This known difference is listed for the fusion owner; the fix belongs in the engine's grouping, so both agree. Fixed after this run (branch `niloofar/evaluation`): fusion now folds case and accents like the app, so new runs count 118 in both; the files here stay as recorded at this run's commit.

More validation values, or confidence calibrated by a model (MS3), would let the strict rule accept values at 1 %.

### Gold clusters are not clean

The fusion container builds the gold clusters from the gold records, the records their provenance attributes name, and the entity-matching labels (`benchmark_adapter.gold_membership`). MaDI-Bench's provenance sometimes names records of other companies that only share a value. For Banca Popolare di Milano, the cluster holds DBpedia's Banca Monte dei Paschi di Siena and FullContact's CASTAGNA MILANO, which share only "Italy". In 14 of the 100 validation clusters, no two of the three sources give the same name (compared ignoring case); these are the 14 names with confidence 0.40. Some are spelling variants of one company (Costco Wholesale, Costco, Costco Wholsale), while others join different companies (Nabors Industries, NACCO Industries, Deep Space Industries). Among the two-source clusters, Kuwait Projects is joined with Google. The Review screen flags such cases as "Possible wrong match". The stand-in is therefore not a perfect oracle: some agreement, such as the shared "Italy", comes from records of other companies.

## Trace of one company

[trace-qualcomm.md](trace-qualcomm.md) follows Qualcomm, a validation company with one record in each source, from the raw CSV rows to the normalized rows, the gold cluster and gold values, the candidate values, the fused value with its confidence and decision, and what the API returns. [trace_company.py](trace_company.py) generates it from the run folder and the running API:

```bash
uv run --project containers/fusion python docs/evidence/ms2-run/trace_company.py \
    --run-id 20261019-1742_tuned_validation_gold \
    --cluster http://www.forbes.com/companies/qualcomm/ > docs/evidence/ms2-run/trace-qualcomm.md
```

The [Review screen screenshot](../../screenshots/review-fusion-run.png) shows the same company's city conflict: San Diego from FullContact against CaliforniaSan Diego from DBpedia, each given by one of the two sources. San Diego is chosen, with confidence 0.50.

## Fusion tests

```bash
cd containers/fusion && uv run --locked --python 3.12 pytest -q
```

**39 passed, 2 skipped** ([pytest-fusion.txt](pytest-fusion.txt), local paths replaced by `<repo>`). The two skipped tests compare against a full MaDI-Bench clone, with `madi_bench/evaluation` and `results/`; `data/raw/madi` holds only the committed inputs, so it does not qualify. Point `MADI_BENCH` at a full clone to run them ([fusion README](../../../containers/fusion/README.md#tests)). CI runs the fusion tests through `just fusion-test`, where the same two skip.

## Design notes

- **Compose does not fail on an optional dependency.** The API depends on fusion with `required: false`, so that `just app` works without the `pipeline` profile (`required` needs Compose 2.20.0 or newer; these runs used v5.0.2). When fusion fails, Compose prints a warning, skips the dependency, and starts the API anyway. `just run` checks the state and exit code of `trustmerge-ingestion` and `trustmerge-fusion` itself (see the `20261019-1740` logs).
- **A failed stage can leave the app down or a partial run behind.** `up` recreates the API and the web server before the pipeline runs. When ingestion fails, they are left created but stopped. Fusion also creates its run folder before it reads any input, and writes `manifest.json` last. On failure, `just run` therefore starts the API and the web server again, and it removes the run folder if it has no `manifest.json`.
- **`dvc add` is guarded.** It is skipped when `data/runs` did not match `data/runs.dvc` before the run (for example, a fresh clone that never pulled `p1_stored`), so the pointer never drops runs another teammate pushed. It is also skipped when a fusion run folder (one with `run.log`) has no `manifest.json`. Imported runs such as `p1_stored` have neither file, so they do not trigger it.
- **`RUN_ID` cannot be required in Compose.** Compose interpolates every service, including those outside the active profiles, so `${RUN_ID:?}` would break `just app`. The service uses `--run-id=${RUN_ID:-}`; with an empty value, fusion names the run itself in the same format.
- **`just fusion-run` passes `--no-deps`.** Fusion now depends on ingestion, and `docker compose run` would otherwise rerun ingestion first.

## Recipe changes after the runs

The runs above used the recipe at `891ab9e`. Review then led to four small changes:

- The dirty check uses `git status --porcelain` and leaves out `data/runs.dvc`. Untracked files, which go into the image builds, now mark the commit `-dirty` too, and the pointer that the previous `just run` rewrote no longer does. Run 2 would have recorded a clean commit.
- When `dvc add` is skipped because `data/runs` differs from the pointer, the message names both causes: runs in the pointer missing here, or runs here not recorded yet (for example from `just fusion-run`).
- `just app-down` adds `--profile pipeline`, so it also removes the exited `trustmerge-ingestion` and `trustmerge-fusion` containers and the network.
- `just compose-check`, now part of `just check` and CI, parses `docker-compose.yml` with and without the `pipeline` profile, so a change that breaks `just app`, such as a required `${RUN_ID:?}`, fails CI.

The new dirty check was tested on a clean tree, with only `data/runs.dvc` changed, with a changed tracked file, and with an untracked file; `just app-down` with `docker compose --profile pipeline down --dry-run`.

## Data versions

- Inputs: `data/raw/madi/` at MaDI-Bench `062058d`, gold version v2. [results/manifest.json](results/manifest.json) records the sha256 of every normalized table, the schema mapping and `sources.json` that fusion read.
- Outputs: each `just run` ran `dvc add data/runs`. The committed pointer [`data/runs.dvc`](../../../data/runs.dvc) records `p1_stored` and both run folders (`md5 33a07abf15fd5a33f593d8f96f584992.dir`, 33 files, 4,481,345 bytes), and `just data-push` uploaded them to the team bucket.
- [results/](results/) keeps small files from run 2 (`metrics.json`, `manifest.json`, `tuned_rules.json`, `curve.csv`, `errors_by_attribute.csv`, `run.log`), so the numbers above can be checked without pulling the DVC data.

## Screenshots

- [running-containers.png](../../screenshots/running-containers.png): the current terminal screenshot shows the successful full Docker pipeline rerun `20261020-2254_tuned_validation_pipeline`, with ingestion, matching, and fusion exiting 0 and the API and frontend running; see the [verified Docker run](../../../README.md#verified-docker-run-and-evaluation). The original 10/19 container and image details remain in [compose-ps.txt](compose-ps.txt) and [docker-images.txt](docker-images.txt).
- [review-fusion-run.png](../../screenshots/review-fusion-run.png): the Review screen of run `20261019-1742_tuned_validation_gold` at http://localhost:3000/runs/20261019-1742_tuned_validation_gold/review, with the queue searched for Qualcomm and its city value open, captured in a 1440 px wide headless Chromium window with no saved review decisions.
