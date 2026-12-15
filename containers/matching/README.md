# matching container

Finds records in the normalized source tables that describe the same company and groups them into clusters.
Fusion reads those clusters to merge each company's records into one. It roughly follows the matching steps of
MaDI-Bench's human-designed P1 pipeline, but replaces P1's hand-set weights with a Splink model that learns its
weights from the data. It uses no labels and no LLM, runs in Docker, and never names a source file in code. The
only fixed column is `name`, which it blocks on.

## Run it

Requires Docker Desktop (running, with 12 GB of memory or more: matching peaks at about 2.3 GiB on the benchmark and
4.1 GiB on a 2,000-row upload chunk, but the worker plans 8 GiB per training process) and ingestion's output in
`data/normalized/`. From the repo root, `scripts/pipeline.sh match` builds the image and runs all 7 steps as the one-shot Compose
service `matching` (`cli.py all`), and `scripts/pipeline.sh run` runs it between ingestion and fusion.

Results land in `data/matching/` at the repo root. Fusion reads them with `--clusters pipeline`.

## Develop it in the container

The matcher runs in three stages. Each one reads the previous stage's files from `/data/matching/`, so you rerun
only the part you change, inside the container, with the code and data live-mounted from your computer:

| Command | Steps | Writes | Prints (check against MaDI's validation labels) |
|---|---|---|---|
| `python cli.py block` | 1-3: load sources, list candidate pairs | `candidates.parquet`, `block.json` | candidates per pair of sources; true pairs kept by blocking |
| `python cli.py score` | 4: train Splink, score the candidates | `pairs.csv`, `models/`, `score.json` | each pair's category weights; true pairs scored at or above `--cutoff` |
| `python cli.py cluster` | 5-7: one-to-one links, clusters | `membership.csv`, `metrics.json`, `manifest.json` | links per pair; true pairs in the same cluster, and labelled non-matches that are |
| `python cli.py` or `python cli.py all` | 1-7 | everything | all of the above |
| `python jev_match.py` | Jev decides the links of one chunk's upload records (see [docs/jev.md](../../docs/jev.md)); needs `cli.py all` first, and `merge` turns its pairs into links | `jev_pairs.csv`, `jev.json` (in the chunk's `matching/`) | none |
| `python cli.py merge` | 5-7 on the chunks of one upload (see "Merging the chunks of one upload") | `membership.csv`, `pairs.csv`, `metrics.json`, `merge.json`, `manifest.json` | links per pair; true pairs in the same cluster, if labels are given |

```bash
containers/matching/docker-shell.sh      # build the image, open a shell in the container
python cli.py block                      # once, or after changing the blocking
python cli.py score                      # after changing comparisons or training (about 1 minute)
python cli.py cluster --cutoff 0.05      # try a stricter cutoff in seconds, without retraining
exit                                     # return to the host shell
```

The checks only count: matching never reads the labels, and they're skipped when the label files aren't there.
They show where true pairs drop out, for example on the Companies validation pairs (default cutoff 0.001):

```
check (validation labels, not used to match): block keeps 319 of 335 true pairs (0.952); 146 labelled non-matches
check (validation labels, not used to match): score keeps 318 of 335 true pairs (0.949); 128 labelled non-matches
check (validation labels, not used to match): cluster (same cluster) keeps 292 of 335 true pairs (0.872); 7 labelled non-matches
```

Options (each has a default that works inside the container):

| Option | Default | What it is |
|---|---|---|
| Stage (first argument) | `all` | `block`, `score`, `cluster`, `merge` or `all` |
| `--normalized-dir` | `/data/normalized` | Folder of normalized CSVs; each one is a source |
| `--schema` | `/data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json` | Gives each column's type |
| `--cutoff` | `0.001` | Keep (`score`) and link (`cluster`) pairs whose match probability is at or above this. `cluster` can use a higher cutoff than `score` did, not a lower one: rerun `score` for that |
| `--min-training-pairs` | `100` | `score`: fewest record pairs each training pass must see for a pair's model to count as trained (step 4). `0` turns off both this check and the untrained-level check, as the tests on 12 companies do |
| `--match-share` | `1` | `score`: share of a borrowing source's records expected in the other source; sets the borrowed model's starting chance |
| `--borrowed-cutoff` | `0.5` | `cluster`: link pairs scored with a borrowed model (see below) at or above this, never below `--cutoff` |
| `--labels-dir` | `/data/raw/madi/use cases/companies/base/input/entitymatching` | MaDI's labelled pairs; only the `*_val.csv` files are read, for the printed checks |
| `--out-dir` | `/data/matching` | Where the outputs go, and where each stage reads the previous stage's |
| `--chunk-dirs` | none | `merge`: the chunks' folders, each with `normalized/` and `matching/` (what `all` wrote for the chunk) |
| `--added-source` | none | `merge`: the source the chunks split, as its CSV name without `.csv` |
| `--jev-cutoff` | `0.5` | `merge`: link Jev's pairs (`jev_pairs.csv` in the chunks) at or above this. Provisional: not yet chosen on validation labels |

## Steps

| Step | What it does |
|---|---|
| 1. Read the schema | Reads `target_schema.json` and labels each column by type: text (name, city), category (country, industry), date (founded), number (assets, revenue) or list (keypeople). |
| 2. Load sources | Loads every `*.csv` in `data/normalized/` except `schema_mapping.csv`. Each file is a source named after the file, and its `record_id` must be unique. Makes the cleaned columns Splink compares: lowercase text and its word list, lowercase categories, the year of each date, numbers, and parsed lists. |
| 3. Candidate pairs (`block`) | 3 sources give 3 pairs. For each pair, lists every two records whose names share a word of 2+ letters (MaDI P1's `TokenBlocker`) in `candidates.parquet`. Only these pairs are scored. |
| 4. Train and score (`score`) | For each pair of sources, compares only the columns both sources fill in. Each column gets similarity levels from its type:<br>**text**: exact, word overlap ≥ 0.6, Jaro-Winkler ≥ 0.88, any shared word<br>**category**: same<br>**date**: same year, within 2 years<br>**number**: within 1%, 5%, 10%<br>**list**: at least one item shared<br>Every column also has "missing" (no evidence either way) and "else" (evidence against).<br>One Splink model per pair, with no labels. The share of matches is estimated from identical names; u values (how often non-matches agree by chance) from all possible pairs; m values (how often matches agree) by EM, run twice, on identical names and then on the same category plus the same first 3 letters of the name. **Categories (country, industry) are the exception:** their m values are measured, not learned: the share of identical-name pairs that disagree on them (at least 30 such pairs, kept between 1% and 99%), fixed before EM. See "Why categories are measured" below. Every candidate pair gets a match probability; `pairs.csv` keeps those at or above `--cutoff`.<br>A pair counts as **trained** only if Splink raised no error, both training passes saw at least `--min-training-pairs` pairs (Splink asks for "at least a few hundred"; the benchmark's pairs see 312 to 7,750), and no similarity level was left untrained; a pair whose source has no names is **skipped**. A pair that is not trained **borrows** a trained pair's model (below). When no pair can be trained, matching stops and says why. |
| 5. Cutoff and one-to-one (`cluster`) | Keeps pairs at or above `--cutoff` (a borrowed pair: `--borrowed-cutoff`), then the greedy one-to-one step of PyDI's `GreedyOneToOneMatchingAlgorithm`: strongest pair first, and each record keeps only its best link to the other source. Tied scores go by record ID; PyDI's own sort left their order to the machine, so a Mac and the cloud could cluster the same pairs differently. |
| 6. Clusters | A cluster holds at most one record per source. The links are added strongest first (ties by record ID), those of trained pairs before borrowed ones, and a link that would put two records of one source into one cluster is dropped; `metrics.json` counts them per pair. Without that rule, weak links chained different companies together: at cutoff 0.001, Forbes's Linde and Principal Financial Group shared a cluster of seven records. Records joined by the links that remain share a cluster (connected components). Unlinked records are clusters of one. Cluster IDs (`c00000`…) are numbered by each cluster's smallest `record_id`, so reruns give the same IDs. |
| 7. Write | `membership.csv`, `metrics.json` and `manifest.json`. Every stage adds to `run.log` (`all` starts it fresh). |

## Outputs

| File | Contents |
|---|---|
| `membership.csv` | `record_id, source, cluster_id`: every record exactly once. Fusion merges each cluster into one company. |
| `candidates.parquet` | `record_id_l, record_id_r`: every pair whose names share a word (step 3). |
| `pairs.csv` | `record_id_l, record_id_r, match_probability`: every candidate scored at or above `--cutoff`, linked or not. Fusion gives each record its highest probability within its cluster. |
| `metrics.json` | Per pair of sources: the columns compared, candidates, category mismatch rates, pairs at or above the cutoff, the cutoff and the links kept, and how the pair was trained: `mode` (`trained`, `borrowed` or `skipped`), for a borrowed pair `borrowed_from` and `borrowed_links_dropped`, for a trained pair `links_dropped_same_source` (links step 6 dropped), `training_pairs` (pairs each training pass saw), `untrained_levels`, `prior` (the chance that two random records match) and `reason` (why it is not trained, else null). Plus `validation_checks` from all three stages. |
| `block.json`, `score.json` | Each stage's own report, with the sha256 of the schema and every source it read; `cluster` gathers them into `metrics.json`. If a source or the schema changed since, `score` and `cluster` stop and say which stage to rerun, so a single-stage rerun never mixes old pairs with new records. |
| `models/` | The Splink model that scored each pair, with its weights. For a borrowed pair, the donor's model with the borrowed starting chance. |
| `manifest.json` | Library versions, settings and the sha256 of every file read and of `candidates.parquet`, `pairs.csv`, `membership.csv`, `metrics.json`, `block.json` and `score.json` (not `models/`). |

Blocking writes the two record IDs as strings in Snappy-compressed Parquet using DuckDB.
Scoring, clustering and Jev can resume older chunks that have `candidates.csv`.
Re-running blocking replaces that file with `candidates.parquet`. Uploads and the files fusion reads still use CSV.

Record IDs are copied unchanged from the normalized files. For example, Exelon's three records share a cluster:

```
record_id,source,cluster_id
http://dbpedia.org/resource/Exelon,dbpedia,c00594
http://www.forbes.com/companies/exelon/,forbes,c00594
fullcontact_1541,fullcontact,c00594
```

## When a pair of sources can't be trained

A small new source, such as a short CSV added through the Agent Platform upload pipeline (`containers/ml-workflow`),
shares too few identical names with the other sources to train a model on: with none Splink stops, with a few it
trains on noise. Such a pair borrows a model trained in the same run (in `score`):

- **Which model:** the trained pair that compares the most of the columns the new pair shares (ties: first by
  name). A column the new source lacks is added empty, so it lands on the "missing" level: no evidence.
- **Its weights as they are,** both the m values (how often matches agree, including the measured category ones)
  and the u values (how often non-matches agree by chance). Re-learning u values on a tiny table would count the
  true matches among the "random" pairs and squeeze the scores of right and wrong links together.
- **The same candidates:** the donor's model scores the new pair's own rows of `candidates.parquet`.
- **Its starting chance** (how likely two random records match) is `--match-share / max(n_left, n_right)`: with
  the default share of 1, every record of the smaller source is expected to be in the other one. That is an upper
  bound, so:
- **A stricter cutoff** in `cluster`, `--borrowed-cutoff` 0.5 instead of `--cutoff`. At the trained pairs' cutoff,
  made-up companies linked to real ones that share a word ("Blue Harbor Bank" to Bank of America). Like
  `--cutoff`, it can be changed by rerunning `cluster` alone.
- **No company gets two records of one source** (step 6, as for every link); borrowed links are added after the
  trained ones, so they never displace one.

`metrics.json` says, per pair, whether it was trained, borrowed or skipped and why. Pairs that train behave exactly
as before, and adding a source changes none of the existing pairs' rows in `pairs.csv`. Evidence on held-out
records: [`docs/evidence/ms3-matching-fallback/`](../../docs/evidence/ms3-matching-fallback/README.md)
(`evidence/fallback_evidence.py`).

## Saved models

Training is most of matching's time: a trained run on the benchmark takes about 15 seconds, 13 of them training
the three pairs (the u values come from a sample of 5 million pairs per pair: [Sampling the u values](#sampling-the-u-values)). With
`--model-store DIR`, `score` saves each trained pair's model and reuses it while nothing it was trained on has changed:

- **Where:** `DIR/<a>__<b>/<key>/model.json` and `meta.json` (what the key is made of, the training counts and
  prior, the commit). On Agent Platform `DIR` is `gs://trustmerge-models/matching` (the step's
  `/gcs/trustmerge-models/matching`), shared by the training and upload pipelines; with Compose it is
  `data/matching-models/`.
- **The key** is the sha256 of both sources' normalized files, the target schema, the training settings
  (`U_SAMPLE_PAIRS`, `SEED`, `MIN_SAME_NAME_PAIRS`, the block column), the Splink and DuckDB versions and
  `MODEL_FORMAT`. `--cutoff` and `--min-training-pairs` are not part of it: they decide what is done with a model,
  so changing them reuses the saved one. Raise `MODEL_FORMAT` in `cli.py` when a code change to the comparisons or
  the training should retire every saved model.
- **Load or train:** a pair whose key is in the store is scored with its saved model, as a borrowed pair is
  (`score_with_model`); the rest train as before and save their model. `pairs.csv`, `membership.csv` and
  `metrics.json` are byte-for-byte the same either way (`tests/integration/test_model_store.py`; on the benchmark a run with every
  model loaded takes about 6 seconds instead of 15). `score.json` records under `model_store` each pair's key and
  whether it was loaded.
- **New or changed sources:** adding a source trains only its own pairs; re-ingesting one source retrains only the
  pairs it is in. Older keys stay in the store, so going back to earlier data finds its models again.
- **Only trained models are saved:** a pair that fails the training checks borrows a model every run, as before.
  `meta.json` is written last and holds the model's sha256, so a half-written or edited model is trained again.
  A store matching can't write to (a local rerun of a cloud pipeline mounts the models bucket read-only) only
  logs a warning.
- **`--retrain`** trains every pair even if its model is saved, and saves the new models.
- **`--wandb`** (the Agent Platform pipelines pass it) logs each newly saved model to Weights & Biases as the
  artifact `matching-model-<a>__<b>`, aliased `key-<first 16 characters of the key>`, in the same project as
  fusion's models (`tracking.py`). On Agent Platform the step gets `WANDB_API_KEY_SECRET`, the Secret Manager name
  of the key, and reads the key as `tm-train` when it starts, as fusion-train does; locally, `WANDB_API_KEY` from
  the repo's `.env`. A run that loads every model logs nothing, and a W&B failure only logs a warning: the store,
  not W&B, is what matching reads back.

## Training pairs in parallel

`--workers N` trains up to N pairs of sources at once in `score`, each in its own process with its own DuckDB
(`0`: one per pair to train, at most one per CPU and one per 8 GiB of the container's memory, so 3 on the 32 GB
step; the default `1` trains one at a time). Only pairs without a saved model go to the workers. The models and every output file are the same as one at a time (`tests/integration/test_workers.py`);
what changes is the time and the memory: on 4 cores the benchmark took 43 s instead of 50 and peaked at 12 GiB
instead of 8, because the two DBpedia pairs, each about 8 GiB at its peak, run side by side. Those figures predate the
u-value sample: a DBpedia pair now peaks at about 2.3 GiB, but the 8 GiB budget per process is unchanged. The Agent Platform
pipelines run the Matching step with `--workers 0` on 16 CPUs and 32 GB. Compose keeps the default, so Docker
Desktop's 12 GB is still enough.

## Experiment: faster matching and missed links

**Check the training data before fitting a model.** On the 20,000-row batch, this cut matching and merge time from **268.2 to 201.2 seconds** on average. It saved 67.0 seconds (25.0%). On the original 10,069-row upload it saved 51.1 seconds (31.4%). Every upload row kept the same DBpedia assignment in all four methods and both trials.

### Matching and merge time

| Method | 10,069 rows · runs 1 / 2 (s) | Mean (s) | 20,000 rows · runs 1 / 2 (s) | Mean (s) |
|---|---:|---:|---:|---:|
| Current matcher | 175.1 / 150.3 | 162.7 | 266.3 / 270.1 | 268.2 |
| Early training check | 113.5 / 109.7 | 111.6 | 198.7 / 203.8 | 201.2 |
| Reuse reference candidates and scores | 181.1 / 133.8 | 157.4 | 309.3 / 254.6 | 282.0 |
| Both changes | 119.3 / 107.9 | 113.6 | 206.1 / 180.7 | 193.4 |

![Matching and merge time for the four methods on both uploads](../../docs/evidence/matching-efficiency/matching-time.png)

We processed 2,000-row chunks in sequence on four cores with a 10 GiB memory limit, no swap and RAM-backed storage. Each method started with an empty model store and reference cache. The two trials ran in opposite orders. Times include the first model fit, chunk matches, cache reads and writes, and the final merge. Ingestion and fusion are outside this timer. Two measurements per method show the observed spread on this machine.

**Why the early check helps.** The current matcher can fit a model, then discard it because the first training pass had fewer than 100 example pairs. Counting those pairs first avoided 11 of 18 possible upload fits on the original and 16 of 30 on the replay. Those pairs still went through the usual fallback, which scores the chunk using a model trained on other sources.

**The reference cache had mixed timing.** On the 20,000-row replay it reused all three fixed reference comparisons across the last nine chunks, avoiding 2,298,915 candidate scores per run. By itself it was 43.0 seconds slower than baseline in one trial and 15.5 seconds faster in the other. Adding it to the early check averaged 7.9 seconds faster on the replay and 2.0 seconds slower on the original. Start with the early check. The benefit of a separate cache needs more runs on the target worker and storage.

**Accuracy and output checks.** The 16 runs covered 128 chunks. Every chunk's candidate, score and membership file matched its baseline byte for byte. So did the final scores and memberships. Of 768 saved models checked against the first baseline, 644 had small differences in the fitted agreement probabilities, including repeated baseline runs. The largest absolute change was 9.9e-15. Every starting probability, donor, training-pair count and model choice agreed. A skipped fit leaves the count of untrained comparison levels blank. [Reproduction steps and audit data](../../docs/evidence/matching-efficiency/README.md).

### Where correct links were lost

On the **original upload**, 9,465 rows had a known DBpedia counterpart. The baseline linked 7,934 correctly, leaving 1,531 misses. The borrowed-model link cutoff accounted for 1,008 of those misses (65.8%). The 20,000-row replay repeated 9,931 company rows. Only one copy can join a given DBpedia record, and one-to-one selection accounted for 73.8% of misses there. Use the original upload to judge accuracy.

| First stage that lost the direct link, among final misses | Original · 10,069 rows | Replay · 20,000 rows |
|---|---:|---:|
| Names never formed a candidate pair | 406 | 805 |
| Below the 0.001 score output cutoff | 0 | 0 |
| Below the link cutoff | 1,008 | 2,051 |
| Lost one-to-one selection | 68 | 8,210 |
| Would put two records from one source in a cluster | 49 | 56 |
| **Missed known counterparts** | **1,531** | **11,122** |

Each missed row is counted once. A correct pair can lose its direct link but still join through a third source. This recovered 39 original rows and 49 replay rows. The table counts only the remaining misses. The [raw results](../../docs/evidence/matching-efficiency/results.json) separate these recoveries, wrong links and unmatched rows at every stage.

![Where known DBpedia counterparts were lost on the original and replay uploads](../../docs/evidence/matching-efficiency/missed-counterparts.png)

### What a lower link cutoff changed

Some source pairs have too little training data and borrow a model trained on other sources. We re-ran the final merge with three link cutoffs for these borrowed models. The scores, candidates, trained-model cutoff and cluster rules stayed fixed.

| Borrowed-model cutoff | Original correct links | Original wrong links | Replay correct links | Replay wrong links |
|---:|---:|---:|---:|---:|
| 0.25 | 8,419 | 151 | 8,109 | 671 |
| **0.50 · current** | **7,934** | **138** | **7,676** | **632** |
| 0.75 | 7,519 | 119 | 7,297 | 494 |

On the original upload, 0.25 raised recall from **83.8% to 88.9%**. That gave 485 more correct links and 13 more wrong links overall. On the replay it added 433 correct links and 39 wrong ones. Wrong links count every uploaded row assigned to the wrong DBpedia record, including rows without a known counterpart.

All three cutoffs linked 291 of 335 positive benchmark validation pairs and 7 of 613 negative pairs on both uploads. Those benchmark checks alone would miss the difference. Test 0.25 on a separate, labeled company upload before choosing a new default.

![Changes in correct and wrong links as the borrowed-model cutoff moves](../../docs/evidence/matching-efficiency/cutoff-accuracy.png)

### How this fits the earlier experiments

- **Sampling.** A grid of seven sample caps and five seeds tested how often two unrelated records agree by chance. The 5-million cap and seed 1 completed a 2,000-row reference-plus-upload chunk within the worker's memory budget. All methods here use those settings. [Sampling grid and results](https://github.com/Niloofark/AC215_TrustMerge/blob/54f2802c56f6e6feddbd21b18c4d485c984febd7/docs/evidence/ms4-u-sample-grid/README.md).
- **Sharing upload models.** One model fitted on 4,000 upload rows saved 48 seconds on the original upload, but lost 660 correct links and added 564 wrong links. The early check here still lets each chunk choose its own model. [Shared-model report and accuracy graphs](https://github.com/Niloofark/AC215_TrustMerge/blob/76fa2637f1d4925bb95eca32c2e28e4c1ecc7e06/containers/matching/README.md#experiment-sharing-models-across-chunks).
- **CSV and Parquet.** The earlier 20,000-row format test timed the full local job, including ingestion and fusion. It averaged 427.8 seconds with CSV candidates and 406.4 seconds with Parquet candidates. Both formats produced the same matches. The ten chunks' candidate files shrank from 372.22 MiB to 7.65 MiB. All methods in the new experiment use Parquet for candidates. [Format comparison and checks](https://github.com/Niloofark/AC215_TrustMerge/pull/94).

## Sampling the u values

Splink estimates the u values (how often two different companies agree by chance) from at most `U_SAMPLE_PAIRS`
random record pairs, seeded with `SEED` (`cli.py`). The cap is **5 million**. It used to be 100 million, above every
pair's count for chunks up to about 9,900 rows, so Splink compared all of a large pair's ~20 million pairs (bigger
chunks were sampled, without a seed). A 2,000-row upload chunk then peaked at
11.1 GiB, and under the cloud worker's 4 cores and 10 GiB it was killed for running out of memory. At 5 million it
peaks at 4.1 GiB, finishes in 34 s instead of 70, and fits those limits.

![Accuracy by cap](../../docs/evidence/ms4-u-sample-grid/accuracy.png)

![Memory and time by cap](../../docs/evidence/ms4-u-sample-grid/memory_time.png)

- **How it was chosen:** 7 caps × 5 seeds, on the benchmark's validation labels and on a hard-DBpedia upload chunk
  whose rows know their DBpedia record. 5 million is the smallest cap where, on every seed, the benchmark has no
  more than 2 fewer true pairs and 1 more labelled non-match than the full count, and the upload no more than 2 fewer
  rows with their own record and 2 more with a wrong one (1 million fails on 25 wrong rows against 18). Smaller caps swing with the seed
  (2 million: 287 to 292 true pairs). Grid, tables and scripts:
  [`docs/evidence/ms4-u-sample-grid/`](../../docs/evidence/ms4-u-sample-grid/README.md).
- **The seed is 1, not 0:** Splink's DuckDB code treats seed 0 as no seed, so a sample with it changes every run.
  `tests/integration/test_run.py` forces a sample, checks it is seeded, and checks a rerun writes the same files.
- **Only the u-value step is capped:** it no longer grows with `TM_CHUNK_ROWS`; blocking, EM and scoring still do
  (only 2,000-row chunks were measured).
- **The result moves a little:** with seed 1 the benchmark keeps 291 of 335 true pairs instead of 292, with the same
  7 labelled non-matches. A seed is not a setting to tune: across seeds 5 million gives 291 or 292.

## Experiment: sharing models across chunks

**Keep per-chunk training as the default.** On the original 10,069-row upload, the shared run was 48 seconds
faster but had 660 fewer correct DBpedia links and 564 more wrong ones. All six chunks had fewer correct links.
The shared fit used trained models for two upload pairs at a 0.001 cutoff; the per-chunk runs borrowed models
for those pairs at 0.5. The comparison does not isolate the effect of sharing weights across chunks.

We compared the standard matcher with an experimental scorer that fits once on 4,000 randomly selected upload rows
(seed 1) plus the three benchmark sources. Each chunk then uses the selected weights and the usual cutoff for that
model. Both arms start cold, score the same 2,000-row chunks and use the same final merge. Time covers matching from
the first operation through that merge, including the shared fit. The local limit was four CPU cores and 10 GiB
of memory with swap disabled. Each arm ran once per upload on December 8, 2026.

| Upload | Method | Matching + merge | Correct DBpedia links | Wrong DBpedia links |
|---|---|---:|---:|---:|
| Original hard DBpedia · 10,069 rows | Per chunk | 158.3 s | 7,934 | 138 |
| | Shared | 110.0 s | 7,274 | 702 |
| Replay stress test · 20,000 rows | Per chunk | 279.1 s | 7,676 | 632 |
| | Shared | 137.9 s | 7,676 | 632 |

![Correct-link recall and wrong-link rate for each upload and training method](../../docs/evidence/shared-chunk-models/upload-accuracy.png)

**Original upload.** Of the 9,465 rows with a known DBpedia counterpart, the share linked to the right record fell
from **83.8% to 76.9%**. The wrong-link rate across all 10,069 rows rose from **1.37% to 6.97%**.
The decline also reached records outside the fit sample. Among those 6,069 upload rows, correct links fell
from 4,777 to 4,352 and wrong links rose from 80 to 427. Across the entire upload, 881 DBpedia assignments changed.

The per-chunk fits borrowed models for all three upload comparisons. Forbes and FullContact were the two
sources for which the shared fit accepted upload-specific models, changing both weights and cutoffs.
On the benchmark validation labels, correct links went from 291 to 292 of 335 and wrong links from 7 to 9.
Those benchmark counts alone would hide the loss on the upload.

**Replay stress test.** The shared run took **50.6% less matching time**. On this fixture both arms borrowed models
for all three upload comparisons, and every uploaded row kept the same DBpedia assignment. Both arms kept
291 of 335 true benchmark pairs and linked 7 labeled non-matches. The fixture repeats 9,931 company rows with
new upload IDs. Two copies compete for one benchmark record under the one-record-per-source rule, which limits
recall here. The original upload gives the more useful quality comparison.

![Change in the counts of correct and wrong DBpedia links for each chunk, measured after merging](../../docs/evidence/shared-chunk-models/chunk-changes.png)

The two fixtures come from one company dataset. The experiment measures final matching clusters with one sample
seed. Fusion quality and end-to-end job time would need their own measurements.
[Reproduction instructions, raw results and verification](../../docs/evidence/shared-chunk-models/README.md).

## Merging the chunks of one upload

The app matches a big upload in chunks. Each chunk is one run of `cli.py all` on the benchmark sources plus some of the
upload's records. `merge` turns the chunks' runs into one result, as if matching had seen the whole upload.

Joining the chunks' `membership.csv` files would not work. Cluster IDs differ from chunk to chunk, and two chunks can link
different upload records to the same benchmark record. Each chunk is right on its own, but together a cluster would hold
two records of one source. So `merge` pools the chunks' links and runs steps 5 to 7 on them once:

```bash
python cli.py merge --chunk-dirs chunks/000 chunks/001 --normalized-dir normalized --added-source upload --out-dir matching
```

`--normalized-dir` is the whole upload's normalized folder (the benchmark sources and all of the upload).

1. **Checks.** Each one that fails stops the run with a message and exit code 2:
   - `--added-source` is a source in `--normalized-dir`, and each chunk has its `normalized/<added-source>.csv`,
     `matching/score.json`, `pairs.csv` and `membership.csv`;
   - each chunk's `score.json` has the sha256 of the same benchmark sources and schema as `--normalized-dir`, and of
     the chunk's own `<added-source>.csv`;
   - no upload record appears twice across the chunks, the chunks together hold exactly the records of
     `<added-source>.csv`, and each chunk's records have the same values as the whole file's (a re-normalized upload
     would otherwise mix links scored on old values into the result);
   - every pair names upload records of its own chunk only (also in `jev_pairs.csv`);
   - either every chunk has a `jev_pairs.csv` or none does, and every pair names known records of the sources in order
     (see "Jev" below);
   - `--cutoff` is not below the cutoff a chunk was scored at.

   The chunks' benchmark pairs are not a check. Each chunk scored them itself, so a score can differ in the last digit
   and a pair at the cutoff edge can be in one chunk's `pairs.csv` only. `merge` uses the first chunk's pairs and counts
   the differences in `merge.json`: `benchmark_pairs_differing` (pairs in both whose scores differ by more than 1e-6)
   and `benchmark_pair_keys_differing` (pairs in the first chunk's file or another's, but not both).
2. **Links.** The benchmark pairs come from the first chunk by folder name. The pairs with the upload come from every
   chunk, each with its chunk's mode (`trained` or `borrowed`) and cutoff (`--cutoff`; a borrowed pair at least
   `--borrowed-cutoff`). A chunk that skipped a pair adds no links for it. Chunks are read in folder-name order, so the
   order of `--chunk-dirs` changes nothing. In a Jev run (below) the pairs with the upload make no links at all.
3. **Steps 5 to 7, with the same functions as `all`.** Each link is cut at the cutoff for its chunk's mode (`--cutoff`, or
   `--borrowed-cutoff` for a borrowed pair). Then `one_to_one` runs
   per pair of sources on all the chunks' links together, strongest first, ties by record ID. So two chunks that link
   different upload records to one benchmark record are settled like any other conflict. Then
   `keep_one_record_per_source` adds the trained links, then the borrowed ones, then Jev's (a run without Jev has none),
   and `build_clusters` numbers the clusters over all the records.

A merge of one chunk writes the same `membership.csv` and `pairs.csv` as `all` did (`tests/integration/test_merge.py` compares the
bytes). One gap remains: each chunk trains its own model for the upload's pairs, so scores from different chunks are not
on one scale.

**Jev.** A chunk run with Jev leaves a `jev_pairs.csv` (`record_id_l, record_id_r, match_probability`), written even when
it holds no pairs. If every chunk has one, this is a Jev run, and **Jev decides the upload's links**: the Splink pairs
with the upload go to `pairs.csv` and make no link. Only two kinds of link are made. The Splink links between benchmark
records are made as in `all`. Jev's pairs go through `one_to_one` per pair of sources at `--jev-cutoff`, and
`keep_one_record_per_source` adds them last, so a Jev link never displaces a benchmark link. So a Splink link that Jev
scored under `--jev-cutoff`, or never scored, is not in a cluster. `pairs.csv` keeps Splink's probabilities, and
`jev_pairs.csv` is the union of the chunks' files. In a Jev run `metrics.json` has no `links_after_one_to_one` for the
pairs with the upload (Splink made none): their `jev` block has the counts, their `mode` is `"jev"` and their `cutoff`
is `--jev-cutoff`. Splink's own values stay under `splink_mode` and `splink_cutoff`, and `borrowed_from`, `prior` and
`training_pairs` still describe the Splink model. So fusion does not take a Jev-decided pair for a borrowed one.

Orientation of a `jev_pairs.csv` row: `record_id_l` is the record of the source that comes first in `source_pairs` order
(sources sorted by name, for example `dbpedia`, `forbes`, `fullcontact`, `upload`), and `record_id_r` is the
record of the other source. A row in the other order, or naming an unknown record, stops `merge` with exit 2. The same
holds for `pairs.csv`.

**After a merge, `metrics.json` can hold `"mixed"`.** When the chunks of a pair disagree, `mode`, `borrowed_from`,
`cutoff` and `prior` are the string `"mixed"` where `all` writes a name or a number (in a Jev run, the upload pairs'
`splink_mode` and `splink_cutoff` instead; each chunk's own values are in its `chunks` list). Fusion's `_matching_pairs` copies `mode`, `borrowed_from`, `cutoff`, `prior` and `training_pairs` from
`metrics.json` into `run.json`, so a reader of `run.json` has to accept `"mixed"` there. A chunk that skipped a pair is
left out of that decision.

| File | Contents |
|---|---|
| `membership.csv` | As in `all`: every record once, with its cluster. |
| `pairs.csv` | The chunks' Splink pairs with the upload, plus the first chunk's benchmark pairs, with Splink's probability, also in a Jev run (where the pairs with the upload make no links). |
| `jev_pairs.csv` | Jev runs only: the union of the chunks' Jev pairs. |
| `metrics.json` | Per pair of sources: `mode` (what the chunks that scored it agree on, else `mixed`; `skipped` if none did), `borrowed_from`, `cutoff` and `prior` (`mixed` when the chunks differ), `training_pairs` (added up pass by pass), `links_after_one_to_one`, the links dropped in step 6, and a `chunks` list with each chunk's own values. A Jev run adds a `jev` block to each pair with the upload; those pairs have `mode` `"jev"`, `cutoff` `--jev-cutoff`, `splink_mode` and `splink_cutoff`, and no `links_after_one_to_one`. Plus `validation_checks`, as in `all`. |
| `merge.json` | `chunks`; `links_dropped_one_to_one_cross_chunk` (links a chunk's own one-to-one kept that the merge dropped); `links_dropped_one_per_source_cross_chunk` (links the merge dropped in step 6 that a chunk kept in its clusters; in a Jev run, benchmark links only, because the chunks' clusters were built on Splink's upload links); `benchmark_pairs_differing` (benchmark pairs whose scores differ between chunks by more than 1e-6); `benchmark_pair_keys_differing` (benchmark pairs in the first chunk's file or another chunk's, but not both). |
| `manifest.json` | As in `all`, with the sha256 of the files read from every chunk. |

## Why categories are measured

Splink's EM learns each column's m values from how it varies alongside the other columns. Forbes and FullContact
share only `name` and `country`. In the training block of identical names, `country` is the only column left, so
EM can only split those pairs by country, and it concluded that true matches disagree on country 0.2% of the time.
A country mismatch then outweighed even an identical name (Schlumberger, United States vs United Kingdom, scored
0.2%), and 35 true validation pairs were dropped. Counting directly, 9.9% of identical-name Forbes/FullContact
pairs disagree on country (FullContact often lists an office's country). That uses no labels, only the
assumption Splink already makes for the prior: records with identical names are mostly the same company. The
measured rates are in `metrics.json`; for pairs with more columns they are close to what EM learned before
(DBpedia/Forbes country: 6.4%, against 2.5% from EM).

## Performance (Companies, base, validation)

Recall here is the share of MaDI's 335 true validation pairs (Forbes↔DBpedia and Forbes↔FullContact) that end
up in the same cluster, as fusion sees them; the last column counts labelled non-matches put in one cluster.
Same normalized data:

| Version | Recall | Labelled non-matches in one cluster |
|---|---|---|
| MS2 (EM learns every weight, cutoff 0.01) | 0.806 (270) | 10 |
| Categories measured, cutoff 0.01 | 0.860 (288) | 8 |
| Categories measured, cutoff 0.001 | 0.881 (295) | 9 |
| The same, with one record per source in a cluster, u values from every pair | 0.872 (292) | 7 |
| **The same, u values from a 5-million-pair sample (default)** | **0.869 (291)** | 7 |

The rows with measured categories break tied scores by record ID in the one-to-one step (step 5). Measured before
that, with PyDI's own tie order on a Mac, the cutoff 0.01 and 0.001 rows were 0.851 (285) with 12 and 0.878 (294)
with 13; the MS2 row is from then. The one-record-per-source rule gives up three true pairs for two fewer labelled non-matches, but the labels only
sample the pairs: what the rule changes most is fusion (below).

The every-pair row's numbers come from the copy of `data/matching/` in DVC (`data/matching.dvc`): after
`scripts/data.sh pull`, `validation_checks` in its `metrics.json` holds them, and its `manifest.json` names the commit
that made it. The default row is the same run with the 5-million sample
([evidence](../../docs/evidence/ms4-u-sample-grid/README.md)); the DVC copy and the fusion score below are not yet
remade with it. The two rows above those come from the earlier copy, made at commit `57f9e45` before the rule (the cutoff
0.01 row with `cluster --cutoff 0.01` on it).

The default cutoff is 0.001, chosen on these validation pairs (`score --cutoff 0.001`, then `cluster` at each
cutoff); the test pairs are scored once, at the end, with it fixed:

| Cutoff | 0.001 | 0.01 | 0.05 | 0.2 |
|---|---|---|---|---|
| Recall | 0.872 | 0.854 | 0.815 | 0.755 |
| Labelled non-matches in one cluster | 7 | 6 | 4 | 4 |
| Links dropped in step 6 | 485 | 278 | 34 | 16 |

- 14,016 records in 11,039 clusters, 2,293 of them with more than one record (cutoff 0.001; 11,339 and 2,124 at 0.01).
  The lower cutoff adds 549 links (3,712 against 3,163). Step 6 drops 485 of the 3,712, because each would put two
  records of one source into one cluster.
- Fusion on these clusters (validation, tuned rules) is right for 0.819 of the graded values, against 0.764 before
  the rule and 0.777 with the MS2 matcher; the best these candidates allow rises from 0.800 to 0.842. The confidence
  model trained on them still meets no 5% threshold, but its lowest error bound falls from 9.4% to 5.7%
  ([evidence](../../docs/evidence/ms3-matching-one-per-source/README.md)).
- MaDI's labels only cover a sample of pairs, so wrong links outside it aren't counted here; fusion's
  evaluation shows their effect. The test pairs are not read.
- MaDI has no labelled pairs for DBpedia↔FullContact, so that pair isn't checked.

## Choosing the cutoff on new data

Without labels, Splink's probabilities run low: true matches often score well under 0.5. The right cutoff depends
on the data. Run `score` once at a low cutoff (for example 0.001), then try `cluster --cutoff` at higher values:
each takes seconds. Look at about 30 pairs in `pairs.csv` near the cutoff, raise it if most pairs just above it
are wrong, and lower it if clear matches sit just below it.

## Tests

```bash
scripts/check.sh matching
```

Most tests check one step on small tables: the attribute types read from the committed Companies schema, the
cleaned columns (blanks become missing, IDs stay text), which files count as sources, the candidate pairs, each
type's similarity levels, the measured category mismatch rates, the columns each pair compares, the cutoff and
one-to-one step (including 3,000 tied pairs in shuffled orders), the one-record-per-source rule (a weak link
that would chain two companies is dropped, the stronger of two conflicting links wins, ties go by record ID,
trained links come before borrowed ones), cluster numbering, the label checks and the manifest.

`tests/integration/test_run.py` runs the whole matcher on three made-up sources. They have twelve companies in common and
share columns the way the real sources do (DBpedia and FullContact: city and key people; DBpedia and Forbes:
assets and revenue). Forbes also has two companies of its own. One of them, Toyota Industries, shares "Toyota"
with Toyota Motor and becomes a candidate pair with FullContact's Toyota Motor; the one-to-one step keeps it out
of that cluster. The tests check that each company ends up in one cluster and the Forbes-only ones stay alone,
that every pair keeps twelve links, that `--cutoff` reaches the one-to-one step, that a rerun writes the
same files (also when a tiny `U_SAMPLE_PAIRS` makes Splink sample the u values), that the three stages run one at a time write the same files as `all`, and that `cluster` alone
accepts a stricter cutoff and refuses a looser one. They also check that every trained pair reports in `metrics.json`
how many links step 6 dropped (none, for twelve clean companies), and that a weak DBpedia–FullContact link that
would chain Exelon to Gannett is dropped and counted.

`tests/integration/test_borrowed.py` adds a fourth, three-record source to them: its pairs borrow a model, a company that
exists elsewhere joins it and a new one stays alone, no company gets two records of one source, the existing
pairs' rows don't change, an empty or one-row source doesn't crash, a pair trained on too few pairs borrows,
errors other than Splink refusing to train stop the run, `cluster` alone applies a new `--borrowed-cutoff` to
the borrowed pairs only (and never one below `--cutoff`), the three stages one at a time write the same files as
`all` with a borrowed pair, `cluster` alone still reads a `score.json` written before the fallback, and trained
and borrowed pairs each report their own count of dropped links.

`tests/integration/test_model_store.py` checks the saved models: a run that fills a store and one that loads from it write the
same files as a run without one, a loaded pair is not trained, `--retrain` trains every pair, a changed source
retrains only its pairs and a new source trains only its own, a half-written or edited model is trained again,
the key follows the inputs and not the cutoff, `--wandb` logs only the models trained in that run and needs
`--model-store`, and neither a W&B failure nor a read-only store stops matching. `tests/integration/test_workers.py` checks that `--workers 0`
writes the same files and models as one pair at a time, also when Splink refuses a pair in a worker (it borrows, as
before), that only pairs without a saved model go to the workers, and that the workers' log lines reach `run.log`.
`tests/integration/test_merge.py` checks `merge`. One chunk merged writes the same `membership.csv` and `pairs.csv` as `all` (a real
run, compared byte for byte). The other tests use small hand-built chunks (`tests/fixtures/merge/`) whose
`membership.csv` comes from the real `cluster` stage: two chunks that link one record keep the stronger link, and on a
tie the smaller record IDs (the loser takes its next best link); reversing the chunk order changes no file; no cluster
holds two records of one source; the cutoff for each chunk's mode applies to its links; a pair's mode is `mixed` only
when the chunks that scored it disagree; benchmark scores that differ in the last digit pass, bigger differences are
counted, and so are benchmark pairs that only some chunks have; in a Jev run Jev decides the upload's links (a Splink
link that Jev scored under its cutoff is in no cluster), the pairs with the upload have `mode` `jev`, and `pairs.csv`
keeps Splink's probabilities; and each failed check (other benchmark data, an upload that changed since the chunks ran,
overlapping or missing upload records, a pair naming another chunk's record, Jev in only some chunks, an unknown record,
a missing chunk file, a `--cutoff` below the chunks' and an `--added-source` that is not a source) exits 2.
CI runs
all of them as the `Matching (pytest)` job.

`tests/integration/test_jev_match.py` checks `jev_match.py` against a fake Jev only (no live calls, no key): which candidates are asked and in what order, that no record ID or non-target column is sent, the `jev_pairs.csv` format and orientation, the exit codes, and one run of `merge` on its output. See [docs/jev.md](../../docs/jev.md).

## Known gaps / next steps

- The 0.001 cutoff was picked on the validation pairs, and the one-record-per-source rule was adopted after seeing
  its effect on validation fusion, so validation numbers are in-sample. The test pairs are scored once, at MS5, with
  both fixed as they are now.
- Most scores tie: pairs that agree on the same columns in the same way get exactly the same probability. The
  one-to-one step breaks those ties by record ID, which is the same on every machine but arbitrary: it moved about
  1,000 clusters compared with the machine's sort order, for better (validation non-matches 13 → 9) and for worse
  (three extra wrong FullContact links in the [fallback evidence](../../docs/evidence/ms3-matching-fallback/README.md)).
  A tie-break that uses the evidence, such as name similarity, would be better.
- Blocking loses 16 true validation pairs whose names share no word. About 12 are renamed or acquired companies
  (France Telecom / Orange) that no name rule can catch.
- A cluster holds at most one record per source, so a source's real duplicates (DBpedia has some) are split.
- When two links conflict, the stronger one wins, which is not always the right one. That costs the three true
  validation pairs the rule loses (295 → 292). For example, Forbes's Mitsubishi Corp loses DBpedia's Mitsubishi
  Corporation (0.44): FullContact's "Mitsubishi" joined DBpedia's Mitsubishi UFJ NICOS (0.95) and then Forbes's
  Mitsubishi (0.81) first. Forbes's China Mobile still joins INQ Mobile (0.03) instead of DBpedia's China Mobile
  (0.004). A weak wrong link between records that don't conflict stays too (Hermès and Zepter International, 0.006).
- A borrowed model can still make a false link: its weights describe other sources. The reviewer sees every
  value's source.

## Notes

- After changing `pyproject.toml`, run `uv lock` and commit `uv.lock` before rebuilding.
- `networkx` is listed in `pyproject.toml` because `cli.py` imports it directly; PyDI already installs it.
