# ingestion container

Loads the MaDI-Bench Companies target schema and source datasets, run in a container.

`python cli.py` runs three steps:

1. Load `target_schema.json` and build the PyDI NormalizationSpec.
2. Load `forbes.csv`, `dbpedia.csv`, `fullcontact.csv` with PyDI `load_csv` (dates to `YYYY-MM-DD`, empty DBpedia
   key people to null).
3. Write one prepared table per source (team guide 5.1 and 5.2): source columns renamed to the target attributes
   with MaDI's `sm_mapping_gold.json`, the source's own ID as `record_id`, plus a `source` column. Attributes a
   source doesn't have are left out. Values are as loaded; normalizing them to the section 6 formats comes next.

Outputs go to the repo's `data/normalized/`: `forbes.csv`, `dbpedia.csv`, `fullcontact.csv` and `sources.json`
(publication and coverage dates from each source's `*_metadata.json`).

## Source data

The data is committed in this repo at `data/raw/madi/use cases/companies/`: MaDI-Bench's `use cases/companies`
folder ([MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench), commit `f6b2b7b0`; see
`data/raw/madi/SOURCE.md`). Only `base/` is used for now; `easy/`, `medium/` and `hard/` are kept for later testing.

The repo's `data/` folder is mounted at `/data` when the container runs (`data/raw` read-only), never copied into
the image. `cli.py` reads from `/data/raw/madi/use cases/companies/base/input` and writes to `/data/normalized`.

## Layout

```
containers/ingestion/
  Dockerfile  pyproject.toml  uv.lock  docker-entrypoint.sh  docker-shell.sh  cli.py
data/
  raw/madi/use cases/companies/   source data (base/input/data/*.csv, ...), read only
  normalized/                     created on the first run (not in git)
```

## Run it

Requires Docker Desktop (running) and git.

```bash
git clone https://github.com/Niloofark/ac215-trust-the-merge.git
cd ac215-trust-the-merge/containers/ingestion

sh docker-shell.sh         # build the image and open a shell inside it (first build takes a few minutes)
python cli.py              # inside the container: runs steps 1 and 2
exit                       # leave the container
```

You should see the 9 target columns printed, then `forbes: 2,000 rows`, `dbpedia: 10,085 rows`,
`fullcontact: 1,931 rows`. The CSV files and `sources.json` appear in `data/normalized/` at the repo root.

Or build and run in one go, without a shell:

```bash
docker build -t trustmerge-ingestion .
docker run --rm -v "$(pwd)/../../data":/data -v "$(pwd)/../../data/raw":/data/raw:ro trustmerge-ingestion cli.py
```

## Notes

- Don't delete `data/normalized/` while the container shell is open; the container keeps writing to the deleted folder.
  Exit and rerun `sh docker-shell.sh` if you do.
- On a Linux host the container user (uid 1000) must be able to write to `data/`. Docker Desktop on macOS and
  Windows needs nothing.
- If you change `pyproject.toml`, run `uv lock` before rebuilding (the build uses `uv sync --frozen`).
