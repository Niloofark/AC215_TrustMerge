# ingestion container

Turns a folder of raw source CSVs into one cleaned table per source, all using the same target schema. Fusion
needs this as input. It roughly follows the steps of MaDI-Bench's Companies workflow, runs in
Docker, and never names a source file in code. Ingestion and normalization are deliberately one container;
there is no separate preprocessing step.

## Run it

Requires Docker Desktop (running) and git. For a new checkout:

```bash
git clone https://github.com/Niloofark/ac215-trust-the-merge.git
cd ac215-trust-the-merge
scripts/pipeline.sh ingest   # build the image, run all 8 steps, exit nonzero if one fails
```

`scripts/pipeline.sh ingest` runs the one-shot `ingestion` service in the root `docker-compose.yml` (profile `pipeline`), with
the same `data/` mounts as `docker-shell.sh`, but with the code baked into the image and no GCP key. It runs
as the image's `app` user (uid 1000), so on a Linux host `data/normalized/` must be writable by uid 1000, which it
is when your own uid is 1000 (`id -u`); Docker Desktop on macOS and Windows handles ownership itself.
`docker-shell.sh` builds its image with your own uid on Linux. For development, open a shell in
`/repo/containers/ingestion`, with the repository mounted at `/repo`, instead:

```bash
containers/ingestion/docker-shell.sh   # build the image, open a shell in the container
python cli.py                          # inside the container: run all 8 steps
exit                                   # return to the host shell
```

Results land in `data/normalized/` at the repo root.

The folders are arguments, so the Agent Platform pipelines (`containers/ml-workflow`) can read the benchmark from
one folder and a run's sources from another. With no arguments, the paths are the ones above:

| Argument | Default | What it is |
|---|---|---|
| `--input-dir` | `/data/raw/madi/use cases/companies/base/input` | The benchmark input folder: `schemamatching/` (target schema, taxonomies, gold mapping) |
| `--data-dir` | `<input-dir>/data` | The source CSVs, one per source, and their `<name>_metadata.json` |
| `--mapping` | `/data/normalized/schema_mapping.csv` | The saved schema mapping (written there when Gemini makes one) |
| `--output-dir` | `/data/normalized` | Where the normalized CSVs, `sources.json` and `manifest.json` go |

The manifest's paths are relative to the folder these four share (`/data` for the defaults, so they read
`data/...` as before).
The source tables, normalized CSVs and cached schema mapping are intentionally committed so teammates can
use them from a clean clone. After changing normalization, regenerate and commit the affected CSVs together
with the code, `manifest.json` and `sources.json`. Other pipeline artifacts remain ignored unless explicitly
tracked with DVC.

Gemini is only called for sources the saved mapping does not cover: all of them when
`data/normalized/schema_mapping.csv` doesn't exist, and only a new source when it does (the pipelines' upload run
passes the person's confirmed mapping, so it calls Gemini only for a source started from the terminal without
one). The mapping used is written to the output folder; the saved mapping at the default path is never rewritten
unless Gemini added a source to it. `scripts/pipeline.sh ingest` passes no
credentials, so it fails at step 3 without that file. To re-run matching, delete that
file and export the path to a GCP service-account key before running `docker-shell.sh`:
`export GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json`. Keep the key outside the repo.
Before using a cached mapping, ingestion checks that its datasets and columns match the loaded input,
that each source has an ID mapping, and that mappings are unambiguous. Switching to an incompatible input
(for example, `hard/` with the saved `base/` mapping) fails with an explanation instead of writing incomplete
tables. Supply a mapping for that input, or remove the old cache to rerun Gemini.

## Tests

From the repository root, with only Docker:

```bash
scripts/check.sh ingestion
```

This runs the tests in the ingestion development container, after checking that `uv.lock` is current.
In the container shell opened above (working directory `/repo/containers/ingestion`), run `pytest -q`.

PR updates run the name-cleanup unit tests, including `Thomas Swan & Co. Ltd.` →
`Thomas Swan & Co.`. Pre-merge checks cached mappings and the translated CSV output. These tests use local fixtures.
`tests/integration/test_versioning.py` also checks the `sources.json` and
`manifest.json` formats, and fails when the committed `data/normalized/manifest.json` no longer matches the
committed files; run `scripts/pipeline.sh ingest` and commit `data/normalized` to fix that.

## Steps

| Step | What it does |
|---|---|
| 1. Load schema | Reads `target_schema.json` (9 columns: id, name, founded, country, city, industry, assets, revenue, keypeople) and builds PyDI's NormalizationSpec from it. |
| 2. Load sources | Loads every `*.csv` in `<input>/data/`. Each file is a source named after the file. |
| 3. Schema matching | The saved mapping; PyDI `LLMBasedSchemaMatcher` on Gemini 2.5 Pro (Vertex AI, temperature 0, 40 sample rows per source) for every source it does not cover. |
| 4. Evaluate | Scores the mapping against `sm_mapping_gold.json` when the input has one. |
| 5. Rename | Renames source columns to target columns and drops the rest. |
| 6. Normalize | PyDI's type rules from the schema, then per column (missing values stay missing):<br>**`name`**: legal form removed, e.g. `Deutsche Börse AG` → `Deutsche Börse`, `Gannett Co., Inc.` → `Gannett` (Group, Holdings, Company kept)<br>**`founded`**: `YYYY-MM-DD`<br>**`country`**: the schema's CLDR name, e.g. `Korea, Republic of` → `South Korea`<br>**`industry`**: GICS name on an exact match, otherwise kept as is (full mapping left for fusion)<br>**`assets`, `revenue`**: commas removed, not rounded, so a value like `2.8` stays visible<br>**`keypeople`**: JSON list, e.g. `["A", "B"]` or `["A"]` |
| 7. Write | One CSV per source: `record_id`, `source`, then the target columns that source has. |
| 8. Record versions | `versioning.py` writes `sources.json` (per-source dates from each `<source>_metadata.json`, in the format fusion reads) and `manifest.json` (code version, MaDI-Bench and PyDI commits, cached or generated mapping, and the sha256 of every file read and written). No timestamps and sorted keys, so a rerun on the same inputs is byte-identical; see [Data versioning](../../README.md#data-versioning). |

## How it differs from MaDI-Bench

- **General, not Companies-specific.** MaDI loads forbes, dbpedia and fullcontact by name and fixes named columns
  (`established`, `Attribute_6`). Here, any CSVs in the input folder are loaded, and every cleaning rule runs on
  target column names after matching. So the same code works for any set of files described by a `target_schema.json`.
- **Gemini instead of GPT-5**, matching the class stack (Vertex AI). The mapping is run once and saved, so later
  runs and teammates don't need a key.
- **Normalization.** Same dates and exact-match GICS step as MaDI. Different: legal forms are removed from names
  (MaDI keeps them); countries use the schema's CLDR names, not pycountry's ISO names ("South Korea", not "Korea,
  Republic of"); money is not rounded (MaDI rounds DBpedia amounts to integers); `keypeople` is always a JSON list.
- **Containerized.** Class-style `Dockerfile` (uv, non-root user) plus `docker-shell.sh`. The repo's `data/` is
  mounted at `/data` (`data/raw` read-only); data is never copied into the image.

## How the data is mounted

The image holds only the code and Python packages. `docker-shell.sh` mounts folders from your computer into the
container when it starts, so the container reads and writes your real files:

| On your computer | In the container | Access | Used for |
|---|---|---|---|
| the repository | `/repo` | read/write | the code; the shell starts in `/repo/containers/ingestion`, edits on your computer show up right away, and PyDI's scratch files go to its `output/` folder |
| `containers/ingestion/` | `/app` | read/write | the same folder at the image's code path |
| `data/` (repo root) | `/data` | read/write | `cli.py` writes its results to `/data/normalized` |
| `data/raw/` | `/data/raw` and `/repo/data/raw` | read-only | the source data, so the pipeline can't change it |
| the `trustmerge-devhome` Docker volume (the shell only) | `/devhome`, the shell's home folder | read/write | your GitHub and Claude Code logins and Git settings, shared by every part's shell ([root README](../../README.md#git-github-and-claude-code-in-the-shell)) |
| your GCP key (only if `GOOGLE_APPLICATION_CREDENTIALS` is set) | `/secrets/gcp-key.json` | read-only | Gemini login for schema matching |

Because these are mounts, not copies, results appear in `data/normalized/` on your computer as soon as the run finishes,
and nothing is lost when the container exits. The data is never baked into the image.

## Performance (Companies, base)

| | Result |
|---|---|
| Rows | forbes 2,000, dbpedia 10,085, fullcontact 1,931 |
| Schema matching | 21/21 correct (precision, recall, F1 = 1.0). MaDI's notebook run with GPT-5: 19/21. |

## Normalization left for later

The exploratory normalization counts below were recorded with the previous `f6b2b7b0` data snapshot;
they have not been remeasured against the current pinned revision in `data/raw/madi/SOURCE.md`.
The cached schema-mapping score above was rechecked against the current pin.

Milestone 1 also listed the steps below. The rules in `cli.py` are generic and were not tuned on any gold file;
the numbers here use only the **validation** split (fusion `validation_set`, `normalization/validation.csv`, and the
train and val entity-matching pairs), never the test split. On that split, suffix removal raised names that exactly
match the gold from 140 to 155 of 225.

- **GICS industry mapping → fusion.** Most values need meaning, not spelling ("Asset management" → Capital Markets),
  so it needs an LLM: exact matching gets 6 of 36 validation cases and fuzzy matching 16. MaDI-Bench's own run doesn't
  use an LLM here either. It has to run before fusion compares industries, or "Regional Banks" and "Bank" look like a conflict.
- **Money scale detection → fusion.** Some DBpedia amounts are millions or billions written as small numbers. A simple
  rule (under 1,000 → billions, under 1M → millions) fixed 33 of 45 such values checked against Forbes but turned 12
  into wrong amounts, because a bare "849" can be either. Fusion can settle these with the other sources.
- **Encoding repair: left as is.** 48 rows (46 DBpedia, 2 FullContact) have broken characters, e.g. "�?guas de
  Portugal". The raw file already lost the character, so it can't be repaired from the text (DBpedia's URI still has
  the right spelling if this matters later).

## Known gaps / next steps

- The input folder is set in `cli.py` (`INPUT_DIR`, Companies `base`); change it to run another domain.
- A `target_schema.json` is required; inferring one with the LLM is not built yet.

## Source data

`data/raw/madi/use cases/companies/`: the Companies datasets from
[MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench) (see `data/raw/madi/SOURCE.md`). Only `base/` is used;
`easy/`, `medium/` and `hard/` are kept for testing.

## Notes

- Don't delete `data/normalized/` while the container shell is open; exit and rerun `sh docker-shell.sh` if you do.
- After changing `pyproject.toml`, run `uv lock` before rebuilding.
