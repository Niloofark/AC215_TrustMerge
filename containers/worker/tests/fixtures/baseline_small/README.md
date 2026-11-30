# baseline_small

A small copy of the benchmark's three sources (Forbes, DBpedia, FullContact) for tests and CI, so a job runs in
seconds instead of the 8 GiB and minutes of the full benchmark. Built by `../make_baseline_small.py` (standard
library only, seed 20261130):

    python containers/worker/tests/fixtures/make_baseline_small.py

| Source | Rows |
|---|---|
| forbes | 1,200 (the first 1,000, plus 200 seeded rows no gold file links) |
| dbpedia | 745 (the rows the gold files pair with those Forbes rows, 200 unlinked, 150 sharing a name with FullContact) |
| fullcontact | 1,253 (the same, with 150 sharing a name with DBpedia) |

The gold files only chose which rows to copy. They are not copied and never go into a job.

**Never use this fixture to report accuracy.** Its rows were picked with the gold files, so far more of them have a
match than in the real data, and a score from them says nothing about the benchmark. It only checks that the pipeline runs.

`data/` holds the CSVs and their `*_metadata.json`. `schema_mapping.csv` is the benchmark's saved mapping, so
ingestion never calls Gemini. `../upload_small.csv` (30 Forbes rows with renamed columns) and
`../upload_small_spec.json` (its `JobSpec`) are the sample upload.

## Why this size

A pair's model counts as `trained` only when each training pass sees at least 100 pairs (`matching/cli.py`,
`DEFAULT_MIN_TRAINING_PAIRS`). Otherwise the pair borrows another pair's model. The first pass counts identical-name
pairs. At 300 Forbes rows only Forbes-FullContact trained. DBpedia-Forbes needed about 900 Forbes rows, and
DBpedia-FullContact never reached 100 inside 1,500 rows per source, because the benchmark has no gold between those
two sources. So the maker also adds names the two hold once each. Result (`metrics.json` of the matching stage):

| Pair | Mode | Pairs seen by the two passes |
|---|---|---|
| dbpedia__forbes | trained | 146, 1005 |
| dbpedia__fullcontact | trained | 217, 442 |
| forbes__fullcontact | trained | 313, 712 |
| each pair with `upload_small` | borrowed (30 rows are too few) | |

## Cost, measured 2026-11-30 with `tm-worker smoke` in the runtime image (6 CPUs, `--memory 10g`)

| Step | Time |
|---|---|
| ingestion | 9 s |
| matching (one chunk, models trained) | 12 s |
| fusion | 4 s |
| whole smoke | 26 s |

Peak memory of the container: 628 MiB by `docker stats` (sampled while it ran), 695 MiB by the container's cgroup
(`memory.peak`). The full benchmark peaks at about 8 GiB.
