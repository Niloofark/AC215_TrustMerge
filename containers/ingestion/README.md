# ingestion container

Loads the MaDI-Bench Companies target schema and source datasets, run in a container.

`python cli.py` runs both steps:

1. Load `target_schema.json` and build the PyDI NormalizationSpec.
2. Load `forbes.csv`, `dbpedia.csv`, `fullcontact.csv` with PyDI `load_csv` (dates to `YYYY-MM-DD`, empty DBpedia
   key people to null).

Outputs go to `output/sources/{forbes,dbpedia,fullcontact}.parquet`.

## Source data

The data is committed in this repo at `src/companies/`: MaDI-Bench's `use cases/companies` folder
([MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench), commit `f6b2b7b0`). Only `base/` is used for now;
`easy/`, `medium/` and `hard/` are kept for later testing.

`src/companies/` is in `.dockerignore`: the data is mounted read-only at `/companies` when the container runs,
never copied into the image.

## Layout

```
containers/ingestion/
  Dockerfile  pyproject.toml  uv.lock  docker-entrypoint.sh  docker-shell.sh  cli.py
  src/companies/      source data (base/input/data/*.csv, ...)
  output/             created on the first run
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
`fullcontact: 1,931 rows`. The parquet files appear in `containers/ingestion/output/sources/`.

Or build and run in one go, without a shell:

```bash
docker build -t trustmerge-ingestion .
docker run --rm -v "$(pwd)/src/companies":/companies:ro -v "$(pwd)/output":/output trustmerge-ingestion cli.py
```

## Notes

- Don't delete `output/` while the container shell is open; the container keeps writing to the deleted folder.
  Exit and rerun `sh docker-shell.sh` if you do.
- On a Linux host the container user (uid 1000) must be able to write to `output/`. Docker Desktop on macOS and
  Windows needs nothing.
- If you change `pyproject.toml`, run `uv lock` before rebuilding (the build uses `uv sync --frozen`).
