# matching container

Finds records in the normalized source tables that describe the same company and groups them into clusters.
Fusion reads those clusters to merge each company's records into one. It roughly follows the matching steps of
MaDI-Bench's human-designed P1 pipeline, but replaces P1's hand-set weights with a Splink model that learns its
weights from the data. It uses no labels and no LLM, runs in Docker, and never names a source file in code. The
only fixed column is `name`, which it blocks on.

## Run it

Requires Docker Desktop (running, with 12 GB of memory or more: matching peaks at about 8 GiB) and ingestion's output in
`data/normalized/`. From the repo root, `scripts/pipeline.sh match` builds the image and runs all 7 steps as the one-shot Compose
service `matching` (`cli.py all`), and `scripts/pipeline.sh run` runs it between ingestion and fusion.

Results land in `data/matching/` at the repo root. Fusion reads them with `--clusters pipeline`.

## Develop it in the container

The matcher runs in three stages. Each one reads the previous stage's files from `/data/matching/`, so you rerun
only the part you change, inside the container, with the code and data live-mounted from your computer:

| Command | Steps | Writes | Prints (check against MaDI's validation labels) |
|---|---|---|---|
| `python cli.py block` | 1-3: load sources, list candidate pairs | `candidates.csv`, `block.json` | candidates per pair of sources; true pairs kept by blocking |
| `python cli.py score` | 4: train Splink, score the candidates | `pairs.csv`, `models/`, `score.json` | each pair's category weights; true pairs scored at or above `--cutoff` |
| `python cli.py cluster` | 5-7: one-to-one links, clusters | `membership.csv`, `metrics.json`, `manifest.json` | links per pair; true pairs in the same cluster, and labelled non-matches that are |
| `python cli.py` or `python cli.py all` | 1-7 | everything | all of the above |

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
check (validation labels, not used to match): cluster (same cluster) keeps 294 of 335 true pairs (0.878); 13 labelled non-matches
```

Options (each has a default that works inside the container):

| Option | Default | What it is |
|---|---|---|
| Stage (first argument) | `all` | `block`, `score`, `cluster` or `all` |
| `--normalized-dir` | `/data/normalized` | Folder of normalized CSVs; each one is a source |
| `--schema` | `/data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json` | Gives each column's type |
| `--cutoff` | `0.001` | Keep (`score`) and link (`cluster`) pairs whose match probability is at or above this. `cluster` can use a higher cutoff than `score` did, not a lower one: rerun `score` for that |
| `--labels-dir` | `/data/raw/madi/use cases/companies/base/input/entitymatching` | MaDI's labelled pairs; only the `*_val.csv` files are read, for the printed checks |
| `--out-dir` | `/data/matching` | Where the outputs go, and where each stage reads the previous stage's |

## Steps

| Step | What it does |
|---|---|
| 1. Read the schema | Reads `target_schema.json` and labels each column by type: text (name, city), category (country, industry), date (founded), number (assets, revenue) or list (keypeople). |
| 2. Load sources | Loads every `*.csv` in `data/normalized/` except `schema_mapping.csv`. Each file is a source named after the file, and its `record_id` must be unique. Makes the cleaned columns Splink compares: lowercase text and its word list, lowercase categories, the year of each date, numbers, and parsed lists. |
| 3. Candidate pairs (`block`) | 3 sources give 3 pairs. For each pair, lists every two records whose names share a word of 2+ letters (MaDI P1's `TokenBlocker`) in `candidates.csv`. Only these pairs are scored. |
| 4. Train and score (`score`) | For each pair of sources, compares only the columns both sources fill in. Each column gets similarity levels from its type:<br>**text**: exact, word overlap ≥ 0.6, Jaro-Winkler ≥ 0.88, any shared word<br>**category**: same<br>**date**: same year, within 2 years<br>**number**: within 1%, 5%, 10%<br>**list**: at least one item shared<br>Every column also has "missing" (no evidence either way) and "else" (evidence against).<br>One Splink model per pair, with no labels. The share of matches is estimated from identical names; u values (how often non-matches agree by chance) from all possible pairs; m values (how often matches agree) by EM, run twice, on identical names and then on the same category plus the same first 3 letters of the name. **Categories (country, industry) are the exception:** their m values are measured, not learned: the share of identical-name pairs that disagree on them (at least 30 such pairs, kept between 1% and 99%), fixed before EM. See "Why categories are measured" below. Every candidate pair gets a match probability; `pairs.csv` keeps those at or above `--cutoff`. |
| 5. Cutoff and one-to-one (`cluster`) | Keeps pairs at or above `--cutoff`, then runs PyDI's `GreedyOneToOneMatchingAlgorithm`: strongest pair first, and each record keeps only its best link to the other source. |
| 6. Clusters | Records joined by any chain of links share a cluster (connected components). Unlinked records are clusters of one. Cluster IDs (`c00000`…) are numbered by each cluster's smallest `record_id`, so reruns give the same IDs. |
| 7. Write | `membership.csv`, `metrics.json` and `manifest.json`. Every stage adds to `run.log` (`all` starts it fresh). |

## Outputs

| File | Contents |
|---|---|
| `membership.csv` | `record_id, source, cluster_id`: every record exactly once. Fusion merges each cluster into one company. |
| `candidates.csv` | `record_id_l, record_id_r`: every pair whose names share a word (step 3). |
| `pairs.csv` | `record_id_l, record_id_r, match_probability`: every candidate scored at or above `--cutoff`, linked or not. Fusion gives each record its highest probability within its cluster. |
| `metrics.json` | Per pair of sources: the columns compared, candidates, category mismatch rates, pairs at or above the cutoff, the cutoff and the links kept; plus `validation_checks` from all three stages. |
| `block.json`, `score.json` | Each stage's own report; `cluster` gathers them into `metrics.json`. |
| `models/` | Each pair's trained Splink model, with its learned weights. |
| `manifest.json` | Library versions, settings and the sha256 of every file read and of `candidates.csv`, `pairs.csv`, `membership.csv` and `metrics.json` (not `models/`). |

Record IDs are copied unchanged from the normalized files. For example, Exelon's three records share a cluster:

```
record_id,source,cluster_id
http://dbpedia.org/resource/Exelon,dbpedia,c00588
http://www.forbes.com/companies/exelon/,forbes,c00588
fullcontact_1541,fullcontact,c00588
```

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
| Categories measured, cutoff 0.01 | 0.851 (285) | 12 |
| **Categories measured, cutoff 0.001 (default)** | **0.878 (294)** | 13 |

The default cutoff is 0.001, chosen on these validation pairs (`score --cutoff 0.001`, then `cluster` at each
cutoff); the test pairs are scored once, at the end, with it fixed:

| Cutoff | 0.001 | 0.01 | 0.05 | 0.2 |
|---|---|---|---|---|
| Recall | 0.878 | 0.851 | 0.815 | 0.761 |
| Labelled non-matches in one cluster | 13 | 12 | 5 | 3 |

- 14,016 records in 10,543 clusters, 2,021 of them with more than one record (cutoff 0.001; 11,055 and 2,008 at 0.01).
  The lower cutoff adds about 550 links, so some clusters grow by chaining; fusion's evaluation shows whether that helps.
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
one-to-one step, cluster numbering, the label checks and the manifest.

`tests/test_run.py` runs the whole matcher on three made-up sources. They have twelve companies in common and
share columns the way the real sources do (DBpedia and FullContact: city and key people; DBpedia and Forbes:
assets and revenue). Forbes also has two companies of its own. One of them, Toyota Industries, shares "Toyota"
with Toyota Motor and becomes a candidate pair with FullContact's Toyota Motor; the one-to-one step keeps it out
of that cluster. The tests check that each company ends up in one cluster and the Forbes-only ones stay alone,
that every pair keeps twelve links, that `--cutoff` reaches the one-to-one step, that a rerun writes the
same files, that the three stages run one at a time write the same files as `all`, and that `cluster` alone
accepts a stricter cutoff and refuses a looser one. CI runs them as the `Matching (pytest)` job.

## Known gaps / next steps

- The 0.001 cutoff was picked on the validation pairs, so validation numbers at it are in-sample.
- Blocking loses 16 true validation pairs whose names share no word. About 12 are renamed or acquired companies
  (France Telecom / Orange) that no name rule can catch.
- Fusion only loads `forbes`, `dbpedia` and `fullcontact` (`SOURCES` in fusion's `config.py`), so records from
  other sources are matched but ignored by fusion.
- A cluster can hold two records from the same source, as in MaDI. Sometimes that's right (DBpedia has duplicate
  entries), and sometimes a weak link merges two companies.
- `data/matching/` is ignored by git and not yet tracked by DVC.

## Notes

- After changing `pyproject.toml`, run `uv lock` and commit `uv.lock` before rebuilding.
- `networkx` is listed in `pyproject.toml` because `cli.py` imports it directly; PyDI already installs it.
