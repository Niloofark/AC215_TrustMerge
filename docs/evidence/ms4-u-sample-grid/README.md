# MS4 U-Value Sample Size (`U_SAMPLE_PAIRS`)

Measured on 2026-12-07 on a 6-core, 23 GB machine, with Splink 4.0.17 and DuckDB 1.5.6 (`containers/matching/uv.lock`).

## Why this was measured

Splink estimates its u values (how often two different companies agree by chance) from random record pairs, at most
`U_SAMPLE_PAIRS` of them. The old value, 100 million, was above every pair's count for chunks up to about 9,900 rows.
So Splink compared **every** pair, about 20 million for each large pair (DBpedia's 10,085 rows × 2,000). Memory grows
with the pairs compared:

- A 2,000-row upload chunk peaked at **11.1 GiB** with no memory limit.
- Under the cloud worker's limits (4 cores, 10 GiB, no swap; `infra/cloud-run/workloads/index.ts`) the same chunk was
  **killed for running out of memory** after about 50 seconds, twice ([cloud_limits.tsv](cloud_limits.tsv)). It died
  on the DBpedia–FullContact benchmark pair, before reaching the upload's own pairs.

The new value, **5 million**, samples instead. The same chunk then finished under those limits in 37 seconds at
4,280 MiB.

## Two things had to change, not one

1. **The seed.** `SEED` was 0. Splink's DuckDB code adds `REPEATABLE(seed)` only `if seed:`, and 0 is false
   (`splink/internals/dialects.py:314`). So seed 0 means an unseeded sample: a different answer every run. The old
   value mostly hid this, because the benchmark and 2,000-row chunks were never sampled. A chunk above about 9,900
   rows (`TM_CHUNK_ROWS` allows 20,000) passed 100 million pairs with DBpedia, so it was sampled without a seed.
   `SEED` is now 1.
2. **The cap.** Chosen by the grid below.

DuckDB's docs only promise a repeatable seeded sample on one thread. Measured on DuckDB 1.5.6, Splink's sample
(ordered by record ID, then `USING SAMPLE bernoulli(p%) REPEATABLE(seed)`) returned the same rows on 1, 2, 4 and 6
threads, up to 3 million rows, far more than the ~30,000 rows it sees here. So the u-value step is not pinned to one
thread: a temporary `cli.py` edit that did so (not included) made runs 2.3 times slower (upload chunk: 77 s against
34 s), and seed 1 of every cap rerun without it matched byte for byte. The DuckDB version is part of every saved
model's key, so an upgrade that samples other rows retrains instead of mixing. `tests/integration/test_run.py` forces a
sample, checks Splink asked for `REPEATABLE(1)`, and compares a rerun's files.

## The grid

7 caps × 5 seeds, each run on two inputs, one process at a time (`--workers 1`, no saved models):

- **Benchmark:** `data/normalized` with MaDI's validation labels. Scored as fusion sees it: a labelled pair is "kept"
  when both records share a cluster. The hard use case's `*_val.csv` files are the same files as base's.
- **Hard upload chunk:** the first 2,000 rows of `companies/hard/input/data/dbpedia.csv`, prepared like the worker
  does (`scripts/prep_upload.py`), matched with the three benchmark sources. Hard DBpedia keeps DBpedia's record
  IDs, so each upload row has an answer: it should land in the same cluster as the DBpedia record with its ID.
  1,881 of the 2,000 rows have one; the other 119 are made-up companies.

**The rule:** the smallest cap where, on every seed, the benchmark has no more than 2 fewer true pairs and 1 more
wrong link than the old setting, and the upload has no more than 2 fewer rows with their own record and 2 more with a
wrong one. (Set before the grid as "within 2 pairs and 1 link, level on the upload". No sampled cap matches the old 18
wrong upload rows on every seed, so "level" got the same tolerance of 2.)

![Accuracy by cap](accuracy.png)

| Cap | Benchmark true pairs (of 335), worst–best seed | Benchmark wrong links, worst | Upload rows with their own DBpedia record (of 1,881), worst–best | Upload rows with a wrong one, worst | Passes |
|---|---|---|---|---|---|
| 0.5M | 289–294 | 8 | 1,556–1,587 | 25 | no |
| 1M | 291–294 | 7 | 1,580–1,591 | 25 | no: 25 wrong upload rows; up to 514 benchmark links flip at 0.5 |
| 2M | 287–292 | 8 | 1,582–1,590 | 26 | no |
| 3M | 289–292 | 7 | 1,577–1,591 | 20 | no |
| **5M** | **291–292** | **7** | **1,580–1,590** | **20** | **yes** |
| 7.5M | 292–292 | 7 | 1,581–1,590 | 20 | yes |
| 10M | 292–292 | 7 | 1,581–1,590 | 20 | yes |
| 100M (old) | 292 | 7 | 1,581 | 18 | — |

5 million is the smallest cap that passes. 7.5 million matches the old benchmark count on every seed, for about
0.7 GiB and 5 seconds more per chunk. The caps that pass put 17 to 20 upload rows with a wrong DBpedia record,
against 18 for the old setting.

![Memory and time by cap](memory_time.png)

| Cap | Benchmark: peak / time | Upload chunk: peak / time |
|---|---|---|
| 1M | 1.04 GiB / 10 s | 2.21 GiB / 22 s |
| 2M | 1.25 GiB / 11 s | 2.79 GiB / 25 s |
| **5M** | **2.31 GiB / 15 s** | **4.06 GiB / 34 s** |
| 7.5M | 3.30 GiB / 18 s | 4.79 GiB / 39 s |
| 10M | 4.34 GiB / 22 s | 5.92 GiB / 47 s |
| 100M (old) | 8.08 GiB / 50 s | 11.08 GiB / 70 s |

The u-value step no longer grows with `TM_CHUNK_ROWS`; blocking, EM and scoring still do. Only 2,000-row chunks
were measured.

## Limits of this evidence

- One machine, one upload chunk, five seeds. The labels only cover a sample of pairs.
- The cap was chosen partly on the first 2,000 rows of hard `dbpedia.csv`. Nothing reports on the hard use case today;
  a hard-tier number reported later should say so.
- The grid's accuracy runs were made with the temporary one-thread pin. Seed 1 of every cap, rerun without it, gave
  the same files byte for byte ([timing.tsv](timing.tsv) comes from those reruns); seeds 2 to 5 were not rerun.
- Fusion was not rerun. The fusion score in the matching README (0.819) is on clusters made with the old setting.
- The DVC copy of `data/matching/` was made with the old setting. Its `manifest.json` still says 100,000,000.
- `WORKER_MEMORY` in `cli.py` still budgets 8 GiB per training process, so `--workers 0` starts no more pairs at once
  than before.
- Every saved model's key includes the cap and the seed, so each pair trains once more after this change.
- The cloud run's own logs were not read. The out-of-memory kill was reproduced locally with the worker's limits.

## Files

- [results.tsv](results.tsv): accuracy of every run (`max_dp` and `flips_05` compare match probabilities with the old setting).
- [timing.tsv](timing.tsv): peak memory and time of seed 1 per cap, final code, plus the old setting.
- [cloud_limits.tsv](cloud_limits.tsv): the chunk under 4 cores and 10 GiB.
- `scripts/`, in the order they ran: `prep_upload.py` (the upload chunk), `run_all.sh` (the old setting and a first
  look), `grid.sh`, `retime.sh`, `run_limited.sh` (cloud limits, with `systemd-run`), then `grid_score.py` and
  `charts.py` (`uv run --with matplotlib`). Each takes the worktree and a scratch folder as arguments.
  `timing.tsv` and `cloud_limits.tsv` were copied by hand from `retime.sh` and `run_limited.sh` output.
