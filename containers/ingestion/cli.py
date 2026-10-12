"""TrustMerge ingestion:

    python cli.py    # Step 1: load the target schema and normalization spec
                     # Step 2: load forbes, dbpedia and fullcontact

Outputs (in OUTPUT_DIR):
    sources/<name>.parquet         each source as loaded, one file per source
"""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from PyDI.io import load_csv
from PyDI.normalization import load_normalization_spec

# Same as the notebook's INPUT_DIR / OUTPUT_DIR. In Docker the companies folder is mounted
# read-only at /companies and outputs go to /output; outside Docker, set the env vars.
COMPANIES_DIR = Path(os.environ.get("COMPANIES_DIR", "/companies"))
INPUT_DIR = COMPANIES_DIR / "base" / "input"  # only the base task is used for now
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/output"))


# ---------------------------------------------------------------- Step 1


def load_schema():
    """Load the JSON Schema and the NormalizationSpec built from it, and save the column list."""
    print("Step 1: load target schema and normalization spec")
    # The 9-column target schema
    schema_path = INPUT_DIR / "schemamatching" / "target_schema.json"

    # Read target schema json into dictionary
    with open(schema_path) as f:
        target_schema = json.load(f)

    # Build PyDI's per-column format rules from the schema, then override two columns:
    # keypeople as a list of names (PyDI skips it otherwise) and founded as YYYY-MM-DD text
    spec = load_normalization_spec(schema_path)
    spec.set_column("keypeople", output_type="list<string>")
    spec.set_column("founded", output_type="string")

    # Show each target column and its output type
    columns = pd.DataFrame(
        [{"column": col, "output_type": col_spec.output_type} for col, col_spec in spec.columns.items()]
    )
    print(columns.to_string(index=False))

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # target_schema: for schema matching; spec: for the translate step
    return target_schema, spec


# ---------------------------------------------------------------- Step 2


def normalize_iso_date_column(df, column):
    """Parse dates to YYYY-MM-DD, keeping values that don't parse."""
    if column not in df.columns:
        return df

    original = df[column]  # raw values
    text = original.astype("string").str.strip()  # as trimmed text
    missing = original.isna() | text.eq("")  # empty or blank cells
    parsed = pd.to_datetime(text, errors="coerce")  # unreadable -> NaT
    normalized = parsed.dt.strftime("%Y-%m-%d")

    # Reformatted date if parsed, else the original text; blanks become missing
    df[column] = normalized.where(parsed.notna(), original)
    df.loc[missing, column] = pd.NA
    return df


def load_sources():
    """Load the three source CSVs with PyDI (notebook cells 8-10) and save each as parquet."""
    print("Step 2: load source datasets")

    # DBpedia: load, label the source, fix dates, empty key people -> missing
    dbpedia = load_csv(INPUT_DIR / "data" / "dbpedia.csv")
    dbpedia.attrs["dataset_name"] = "dbpedia"
    normalize_iso_date_column(dbpedia, "established")
    dbpedia["keypeople_name"] = dbpedia["keypeople_name"].apply(lambda x: x if x else np.nan)

    # Forbes: load and label
    forbes = load_csv(INPUT_DIR / "data" / "forbes.csv")
    forbes.attrs["dataset_name"] = "forbes"

    # FullContact: anonymous columns; Attribute_6 is the founding date
    fullcontact = load_csv(INPUT_DIR / "data" / "fullcontact.csv")
    fullcontact.attrs["dataset_name"] = "fullcontact"
    normalize_iso_date_column(fullcontact, "Attribute_6")

    sources = {"forbes": forbes, "dbpedia": dbpedia, "fullcontact": fullcontact}

    # Save as parquet (keeps types) for the next container
    out_dir = OUTPUT_DIR / "sources"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, df in sources.items():
        print(f"  {name}: {len(df):,} rows, columns={list(df.columns)}")
        df.attrs = {}  # parquet can't store PyDI's provenance attrs
        df.to_parquet(out_dir / f"{name}.parquet", index=False)
    print(f"  wrote {out_dir}")
    return sources


def main():
    load_schema()
    load_sources()


# Run only when called as `python cli.py`, not on import
if __name__ == "__main__":
    main()
