# MS4 Throughput Evidence

Measured on 2026-11-30 with `scripts/throughput.sh`, using the full 10,069-row DBpedia hard input. The machine had 6 CPUs, 23 GB of RAM, 23.5 GiB assigned to Docker, and 11 GB available when the test began.

| Workers | Chunk rows | Chunks | Input rows | Time | Rows/min | Peak worker memory | Failed API polls | Job state |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 2,000 | 6 | 10,069 | 4.3 min | 2,324 | 8,081 MiB | 0 | succeeded |
| 1 | 20,000 | 1 | 10,069 | 34.5 min | 292 | 10,240 MiB | 4 | succeeded |

The `api_poll_failures` values were backfilled from the saved terminal output by counting observed HTTP 503 responses: zero for the first job and four for the second. The original script did not count failed polls or record curl transport errors, so these rows are not raw output from the current script and the backfilled counts may omit transport failures.

The two-worker run was skipped. The plan requires at least 20 GB available before starting two workers, and this machine had 11 GB. These results compare chunk sizes on one worker. They do not measure worker scaling.

The one-chunk run reached the worker's 10 GiB memory cap (`memory.peak` was 10,240 MiB). It may have been slowed by memory pressure. The run did not capture cgroup memory events, so the cause of the 503 responses is not confirmed. The job still succeeded.

Both jobs produced 24,085 matching records. Comparing their membership files found 2,978 records in different clusters (12.36%); no records appeared in only one run. Chunking changes the matching result, so these runs are not accuracy-equivalent.

Captured results: [results.tsv](results.tsv) and [compare.txt](compare.txt). Mapping: [dbpedia_hard_mapping.json](dbpedia_hard_mapping.json).

Reproduce the run from the repository root:

```bash
flock -n "${XDG_RUNTIME_DIR:-$HOME}/.trustmerge-e2e.lock" \
  scripts/throughput.sh \
  --file 'data/raw/madi/use cases/companies/hard/input/data/dbpedia.csv' \
  --mapping docs/evidence/ms4-throughput/dbpedia_hard_mapping.json \
  --workers '1' --compare
```