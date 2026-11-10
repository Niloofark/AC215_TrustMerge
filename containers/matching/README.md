# matching container

Finds records in the normalized source tables that describe the same company and groups them into clusters.
Fusion reads those clusters to merge each company's records into one. It roughly follows the matching steps of
MaDI-Bench's human-designed P1 pipeline, but replaces P1's hand-set weights with a Splink model that learns its
weights from the data. It uses no labels and no LLM, runs in Docker, and never names a source file in code. The
only fixed column is `name`, which it blocks on.

## Run it

Requires Docker Desktop (running, with 12 GB of memory or more: matching peaks at about 8 GiB) and ingestion's output in
`data/normalized/`. From the repo root, `scripts/pipeline.sh match` builds the image and runs all 7 steps as the one-shot Compose
service `matching`, and `scripts/pipeline.sh run` runs it between ingestion and fusion. For development, open a shell in
`/repo/containers/matching`, with the repository mounted at `/repo`:

```bash
containers/matching/docker-shell.sh   # build the image, open a shell in the container
python cli.py                         # inside the container: run all 7 steps
exit                                  # return to the host shell
```

Results land in `data/matching/` at the repo root. Fusion reads them with `--clusters pipeline`.

Options (each has a default that works inside the container):

| Option | Default | What it is |
|---|---|---|
| `--normalized-dir` | `/data/normalized` | Folder of normalized CSVs; each one is a source |
| `--schema` | `/data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json` | Gives each column's type |
| `--cutoff` | `0.01` | Link pairs whose match probability is at or above this. Values below 0.01 behave like 0.01, because pairs under 0.01 are never scored (step 4) |
| `--min-training-pairs` | `100` | Fewest record pairs each training pass must see for a pair's model to count as trained (step 4). `0` turns the size checks off, as the tests on 12 companies do |
| `--out-dir` | `/data/matching` | Where the outputs go |

## Steps

| Step | What it does |
|---|---|
| 1. Read the schema | Reads `target_schema.json` and labels each column by type: text (name, city), category (country, industry), date (founded), number (assets, revenue) or list (keypeople). |
| 2. Load sources | Loads every `*.csv` in `data/normalized/` except `schema_mapping.csv`. Each file is a source named after the file, and its `record_id` must be unique. Makes the cleaned columns Splink compares: lowercase text and its word list, lowercase categories, the year of each date, numbers, and parsed lists. |
| 3. Set up each pair of sources | 3 sources give 3 pairs. For each pair, compares only the columns both sources fill in, and blocks on `name`. Each column gets similarity levels from its type:<br>**text**: exact, word overlap ≥ 0.6, Jaro-Winkler ≥ 0.88, any shared word<br>**category**: same<br>**date**: same year, within 2 years<br>**number**: within 1%, 5%, 10%<br>**list**: at least one item shared<br>Every column also has "missing" (no evidence either way) and "else" (evidence against). |
| 4. Train and score | One Splink model per pair, with no labels. Blocking: only records that share a name word of 2+ letters are compared. Training: the share of matches is estimated from identical names; u values (how often non-matches agree by chance) from all possible pairs; m values (how often matches agree) by EM, run twice, on identical names and then on the same category plus the same first 3 letters of the name. Every candidate pair gets a match probability, and pairs under 0.01 are dropped. A pair counts as **trained** only if Splink raised no error, both training passes saw at least `--min-training-pairs` pairs (Splink asks for "at least a few hundred"; the benchmark's pairs see 312 to 7,750), and no similarity level was left untrained; a pair whose source has no names is **skipped**. Only trained pairs give links. When no pair can be trained, matching stops and says why. |
| 5. Cutoff and one-to-one | Keeps pairs at or above `--cutoff`, then runs PyDI's `GreedyOneToOneMatchingAlgorithm`: strongest pair first, and each record keeps only its best link to the other source. |
| 6. Clusters | Records joined by any chain of links share a cluster (connected components). Unlinked records are clusters of one. Cluster IDs (`c00000`…) are numbered by each cluster's smallest `record_id`, so reruns give the same IDs. |
| 7. Write | The files below, plus `run.log`. |

## Outputs

| File | Contents |
|---|---|
| `membership.csv` | `record_id, source, cluster_id`: every record exactly once. Fusion merges each cluster into one company. |
| `pairs.csv` | `record_id_l, record_id_r, match_probability`: every pair scored 0.01 or higher, linked or not. Fusion reads it but doesn't use the probabilities yet. |
| `metrics.json` | Per pair of sources: the columns compared, the blocking column, the cutoff and the links kept, and how the pair was trained: `mode` (`trained`, `untrained` or `skipped`), `training_pairs` (pairs each training pass saw), `untrained_levels`, `prior` (the learned chance that two random records match) and `reason` (why it is not trained, else null). |
| `models/` | Each pair's trained Splink model, with its learned weights. |
| `manifest.json` | Library versions, settings and the sha256 of every file read and of `pairs.csv`, `membership.csv` and `metrics.json` (not `models/`). |

Record IDs are copied unchanged from the normalized files. For example, Exelon's three records share a cluster:

```
record_id,source,cluster_id
http://dbpedia.org/resource/Exelon,dbpedia,c00588
http://www.forbes.com/companies/exelon/,forbes,c00588
fullcontact_1541,fullcontact,c00588
```

## Performance (Companies, base)

The 0.01 cutoff is a floor, not a tuned optimum. It is the same value below which pairs are never scored
(`MIN_PAIR_PROBABILITY`, step 4), so at this cutoff every scored pair passes and the one-to-one step alone decides
the links. Of the cutoffs tried on MaDI-Bench's validation pairs (0.01 to 0.9), 0.01 gave the best mean F1; lower
values were not tried. Test pairs were then scored once at 0.01. An earlier version of this container chose a
0.2 cutoff by looking at test F1, so the test pairs have been seen before. Pair F1, after the one-to-one step:

| Pair | Validation | Test | P1 test (rerun on the same data) |
|---|---|---|---|
| DBpedia↔Forbes | 0.924 | 0.909 | 0.921 |
| Forbes↔FullContact | 0.869 | 0.834 | 0.850 |

- 14,016 records in 11,175 clusters, 1,974 of them with more than one record.
- MaDI's labels only cover a sample of pairs, so wrong links outside it aren't counted here; fusion's
  evaluation shows their effect.
- MaDI has no labelled pairs for DBpedia↔FullContact, so that pair isn't scored.

## Choosing the cutoff on new data

Without labels, Splink's probabilities run low: true matches often score well under 0.5. The right cutoff depends
on the data. After a run, look at about 30 pairs in `pairs.csv` near the cutoff. Raise it if most pairs just above
it are wrong, and lower it if clear matches sit just below it. It cannot go below 0.01: `pairs.csv` holds nothing
under 0.01, so at the default there is nothing below the cutoff to look at, and only raising it can be checked.

## Tests

```bash
scripts/check.sh matching
```

Most tests check one step on small tables: the attribute types read from the committed Companies schema, the
cleaned columns (blanks become missing, IDs stay text), which files count as sources, each type's similarity
levels, the columns each pair compares, the cutoff and one-to-one step, cluster numbering, and the output files
fusion reads.

`tests/test_run.py` runs the whole matcher on three made-up sources. They have twelve companies in common and
share columns the way the real sources do (DBpedia and FullContact: city and key people; DBpedia and Forbes:
assets and revenue). Forbes also has two companies of its own. One of them, Toyota Industries, shares "Toyota"
with Toyota Motor and becomes a candidate pair with FullContact's Toyota Motor; the one-to-one step keeps it out
of that cluster. The tests check that each company ends up in one cluster and the Forbes-only ones stay alone,
that every pair keeps twelve links, that `--cutoff` reaches the one-to-one step, and that a rerun writes the
same files. CI runs them as the `Matching (pytest)` job.

## Known gaps / next steps

- `--cutoff` below 0.01 has no effect, yet `metrics.json` and `manifest.json` record the value given. Scoring
  down to a lower cutoff, or rejecting one below 0.01, is still to do.
- Fusion only loads `forbes`, `dbpedia` and `fullcontact` (`SOURCES` in fusion's `config.py`), so records from
  other sources are matched but ignored by fusion.
- A cluster can hold two records from the same source, as in MaDI. Sometimes that's right (DBpedia has duplicate
  entries), and sometimes a weak link merges two companies.
- `data/matching/` is ignored by git and not tracked by DVC.

## Notes

- After changing `pyproject.toml`, run `uv lock` and commit `uv.lock` before rebuilding.
- `networkx` is listed in `pyproject.toml` because `cli.py` imports it directly; PyDI already installs it.
