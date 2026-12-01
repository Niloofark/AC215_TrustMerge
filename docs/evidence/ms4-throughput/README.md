# MS4 Throughput Evidence

Measured on 2026-11-30 with `scripts/throughput.sh`, using the full 10,069-row DBpedia hard input. The machine had 6 CPUs, 23 GB of RAM, 23.5 GiB assigned to Docker, and 11 GB available when the test began.

| Workers | Chunk rows | Chunks | Input rows | Time | Rows/min | Peak worker memory | Job state |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 2,000 | 6 | 10,069 | 4.3 min | 2,324 | 8,081 MiB | succeeded |
| 1 | 20,000 | 1 | 10,069 | 34.5 min | 292 | 10,240 MiB | succeeded |

The two-worker run was skipped. The plan requires at least 20 GB available before starting two workers, and this machine had 11 GB. These results compare chunk sizes on one worker. They do not measure worker scaling.

Both jobs produced 24,085 matching records. Comparing their membership files found 2,978 records in different clusters (12.36%); no records appeared in only one run. Chunking changes the matching result, so these runs are not accuracy-equivalent.

While the 34.5-minute job was matching, some status polls returned HTTP 503. The job continued and finished successfully. The cause was not established in this run.

Raw results: [results.tsv](results.tsv) and [compare.txt](compare.txt). Mapping: [dbpedia_hard_mapping.json](dbpedia_hard_mapping.json).

Reproduce the run from the repository root:

```bash
flock -n "${XDG_RUNTIME_DIR:-$HOME}/.trustmerge-e2e.lock" \
  scripts/throughput.sh \
  --file 'data/raw/madi/use cases/companies/hard/input/data/dbpedia.csv' \
  --mapping docs/evidence/ms4-throughput/dbpedia_hard_mapping.json \
  --workers '1' --compare
```