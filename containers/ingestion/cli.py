"""TrustMerge ingestion, general version (follows MaDI's companies_workflow.ipynb, Part 1):

    python cli.py    # Step 1: load the target schema and normalization spec
                          # Step 2: load every CSV in the data folder
                          # Step 3: schema matching with Gemini (or the saved mapping)
                          # Step 4: score the mapping against the gold mapping, if there is one
                          # Step 5: rename columns to the target schema
                          # Step 6: normalize the values (dates, numbers, countries, industries)
                          # Step 7: write one CSV per source

Nothing here knows the source files: each CSV in INPUT_DIR / "data" is a source, named after its file.

Outputs:
    /data/normalized/schema_mapping.csv   the mapping from step 3; delete it to run Gemini again
    /data/normalized/<name>.csv           record_id, source, then the target attributes the source has
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from PyDI.io import load_csv
from PyDI.normalization import load_normalization_spec, transform_dataframe
from PyDI.schemamatching import LLMBasedSchemaMatcher, SchemaMappingEvaluator, SchemaTranslator

# The repo's data/ folder is mounted at /data (data/raw read-only)
INPUT_DIR = Path("/data/raw/madi/use cases/companies/base/input")
OUTPUT_DIR = Path("/data/normalized")

# Saved mapping, so reruns don't call Gemini
MAPPING_PATH = Path("/data/normalized/schema_mapping.csv")

# Taxonomy mappings for country and industry, written by PyDI in step 6 (output/ is gitignored)
TAXONOMY_CACHE_DIR = Path("output/normalization")

# Gemini on Vertex AI; credentials come from GOOGLE_APPLICATION_CREDENTIALS
GEMINI_MODEL = "gemini-2.5-pro"
GCP_PROJECT = "trustmerge"
GCP_LOCATION = "us-central1"


# ---------------------------------------------------------------- Step 1 (notebook cell 6)


def load_schema():
    """Load the JSON Schema, the NormalizationSpec built from it, and an empty target DataFrame."""
    print("Step 1: load target schema and normalization spec")
    schema_path = INPUT_DIR / "schemamatching" / "target_schema.json"
    # Target columns with types and descriptions; the matcher shows these to Gemini (step 3)
    with open(schema_path) as f:
        target_schema = json.load(f)

    # Per-column normalization rules, used in step 6; their column names are also the target columns.
    # Overrides: keypeople as a list of names (PyDI skips it otherwise) and founded as YYYY-MM-DD text
    spec = load_normalization_spec(schema_path)
    spec.set_column("keypeople", output_type="list<string>")
    spec.set_column("founded", output_type="string")
    target_columns = list(spec.columns.keys())

    # Empty target table (column names only): an empty table with the target columns that the matcher compares against
    df_target = pd.DataFrame(columns=target_columns)
    df_target.attrs["dataset_name"] = "target_schema"

    print(f"  target columns: {target_columns}")
    return target_schema, spec, df_target


# ---------------------------------------------------------------- Step 2 (notebook cells 8-10)


def load_sources():
    """Load every CSV in the data folder; each one is a source named after its file."""
    print("Step 2: load source datasets")
    sources = {}
    for path in sorted((INPUT_DIR / "data").glob("*.csv")):
        df = load_csv(path)
        df.attrs["dataset_name"] = path.stem
        sources[path.stem] = df
        print(f"  {path.stem}: {len(df):,} rows, columns={list(df.columns)}")
    return sources


# ---------------------------------------------------------------- Step 3 (notebook cells 12-14)


def match_schemas(sources, target_schema, df_target):
    """Map each source's columns to the target schema with Gemini, or reuse the saved mapping."""
    print("Step 3: schema matching")
    if MAPPING_PATH.exists():
        print(f"  using saved mapping {MAPPING_PATH} (delete it to run Gemini again)")
        return pd.read_csv(MAPPING_PATH)

    # Imported here so runs with a saved mapping don't need Gemini set up
    from langchain_google_genai import ChatGoogleGenerativeAI

    matcher = LLMBasedSchemaMatcher(
        chat_model=ChatGoogleGenerativeAI(
            model=GEMINI_MODEL,
            vertexai=True,
            project=GCP_PROJECT,
            location=GCP_LOCATION,
            temperature=0,  # set on the model: the matcher's own temperature isn't passed on
        ),
        num_rows=40,
        target_schema=target_schema,
    )

    mappings = []
    for name, df in sources.items():
        mapping = matcher.match(df, df_target)
        print(f"  {name}: {len(mapping)} columns matched")
        mappings.append(mapping)

    mapping = pd.concat(mappings, ignore_index=True)
    MAPPING_PATH.parent.mkdir(parents=True, exist_ok=True)
    mapping.to_csv(MAPPING_PATH, index=False)
    print(f"  wrote {MAPPING_PATH}")
    return mapping


# ---------------------------------------------------------------- Step 4 (notebook cell 16)


def evaluate_mapping(mapping):
    """Score the mapping against the gold mapping, when the input has one."""
    gold_path = INPUT_DIR / "schemamatching" / "sm_mapping_gold.json"
    if not gold_path.exists():
        print("Step 4: no gold mapping, skipping evaluation")
        return

    print("Step 4: evaluate schema matching against the gold mapping")
    with open(gold_path) as f:
        gold = json.load(f)
    gold_df = pd.DataFrame(gold["mappings"] + gold.get("workflow_derived_mappings", []))

    overall = SchemaMappingEvaluator.evaluate(mapping, gold_df, complete=True)
    print(f"  all sources: precision={overall['precision']:.2f} recall={overall['recall']:.2f} f1={overall['f1']:.2f}")
    for name in sorted(gold_df["source_dataset"].unique()):
        metrics = SchemaMappingEvaluator.evaluate(
            mapping[mapping["source_dataset"] == name],
            gold_df[gold_df["source_dataset"] == name],
            complete=True,
        )
        print(f"  {name}: precision={metrics['precision']:.2f} recall={metrics['recall']:.2f} f1={metrics['f1']:.2f}")


# ---------------------------------------------------------------- Step 5 (notebook cells 18 and 22)


def translate_sources(sources, mapping, df_target):
    """Rename each source's columns to the target schema and keep only the target columns."""
    print("Step 5: rename columns to the target schema")
    translator = SchemaTranslator()
    translated = {}
    for name, df in sources.items():
        # Rename only; the values are normalized in step 6
        df = translator.translate(df, mapping)

        # Only keep target columns
        columns = [c for c in df_target.columns if c in df.columns]
        translated[name] = df[columns].copy()
        print(f"  {name}: columns={columns}")
    return translated


# ---------------------------------------------------------------- Step 6 (notebook cells 8, 10 and 18)


def normalize_iso_date_column(df, column):
    if column not in df.columns:
        return df

    original = df[column]
    text = original.astype("string").str.strip()
    missing = original.isna() | text.eq("")
    parsed = pd.to_datetime(text, errors="coerce")
    normalized = parsed.dt.strftime("%Y-%m-%d")
    df[column] = normalized.where(parsed.notna(), original)
    df.loc[missing, column] = pd.NA
    return df


def normalize_sources(sources, spec):
    """Normalize the values of every source. Runs on the target column names, so it works for any source."""
    print("Step 6: normalize values")
    spec.set_column("country", country_format="name")

    normalized = {}
    for name, df in sources.items():
        # Dates to YYYY-MM-DD (MaDI did this on dbpedia "established" and fullcontact "Attribute_6")
        normalize_iso_date_column(df, "founded")

        # Empty key people to missing (MaDI did this on dbpedia "keypeople_name")
        if "keypeople" in df.columns:
            df["keypeople"] = df["keypeople"].apply(lambda x: x if x else np.nan)

        # Remove , from financials (MaDI did this on dbpedia "total_assets_val" and "annual_income")
        for col in ["assets", "revenue"]:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(",", "", regex=False)
                df[col] = pd.to_numeric(df[col], errors="coerce")
                df[col] = df[col].round().astype("Int64")

        # The spec's rules from the target schema: types, country names, country and industry taxonomies.
        # Same as MaDI's translate(..., normalize=spec, on_failure="keep"); "keep" is the spec's default
        result = transform_dataframe(
            df,
            spec,
            schema_base_path=str(INPUT_DIR.parent),  # the schema's taxonomy paths start at input/
            taxonomy_cache_dir=str(TAXONOMY_CACHE_DIR),  # data/raw is read-only
        )
        df = result.dataframe

        # Force-fix financials to actual numbers
        for col in ["assets", "revenue"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")

        normalized[name] = df
        print(f"  {name}: {result.total_transformed:,} values normalized, {result.total_failed:,} could not be and were kept as they were")
    return normalized


# ---------------------------------------------------------------- Step 7


def write_sources(sources):
    """Write one CSV per source: record_id, source, then the target attributes it has."""
    print("Step 7: write one CSV per source")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, df in sources.items():
        # The id becomes record_id, as the team guide's 5.1 asks
        table = df.rename(columns={"id": "record_id"})
        table.insert(1, "source", name)

        out_path = OUTPUT_DIR / f"{name}.csv"
        table.to_csv(out_path, index=False)
        print(f"  {name}: {len(table):,} rows, columns={list(table.columns)} -> {out_path}")


def main():
    # Fail early with a clear message if data/ wasn't mounted
    assert INPUT_DIR.exists(), f"MaDI input folder not found: {INPUT_DIR} (is data/ mounted at /data?)"

    target_schema, spec, df_target = load_schema()
    sources = load_sources()
    mapping = match_schemas(sources, target_schema, df_target)
    evaluate_mapping(mapping)
    translated = translate_sources(sources, mapping, df_target)
    normalized = normalize_sources(translated, spec)
    write_sources(normalized)


# Run only when called as `python cli.py`, not on import
if __name__ == "__main__":
    main()
