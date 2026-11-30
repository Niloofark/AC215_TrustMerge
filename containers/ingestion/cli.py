"""TrustMerge ingestion:

    python cli.py [--input-dir DIR] [--data-dir DIR] [--mapping FILE] [--output-dir DIR]
                          # Step 1: load the target schema and normalization spec
                          # Step 2: load every CSV in the data folder
                          # Step 3: schema matching: the saved mapping, Gemini for sources it does not cover
                          # Step 4: score the mapping against the gold mapping, if there is one
                          # Step 5: rename columns to the target schema
                          # Step 6: normalize the values (dates, numbers, countries, industries, names)
                          # Step 7: write one CSV per source
                          # Step 8: write sources.json and manifest.json (versioning.py)

Nothing here knows the source files: each CSV in the data folder is a source, named after its file.

Arguments (the defaults are the paths in the Compose and dev containers, where data/ is mounted at /data):
    --input-dir   the benchmark input folder, with schemamatching/ (default INPUT_DIR)
    --data-dir    the source CSVs and their <name>_metadata.json (default <input-dir>/data)
    --mapping     the saved schema mapping (default MAPPING_PATH)
    --output-dir  where the outputs go (default OUTPUT_DIR)

Outputs (in the output folder):
    schema_mapping.csv   the mapping from step 3 (by default at MAPPING_PATH); delete it to run Gemini again
    <name>.csv           record_id, source, then the target attributes the source has
    sources.json         per-source dates for fusion, from <name>_metadata.json
    manifest.json        code and data versions, and the sha256 of every file read and written
"""

import argparse
import ast
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
from PyDI.io import load_csv
from PyDI.normalization import load_normalization_spec, transform_dataframe
from PyDI.normalization.integrations.country import normalize_country
from PyDI.schemamatching import LLMBasedSchemaMatcher, SchemaMappingEvaluator, SchemaTranslator

import versioning

# The repo's data/ folder is mounted at /data (data/raw read-only)
INPUT_DIR = Path("/data/raw/madi/use cases/companies/base/input")
OUTPUT_DIR = Path("/data/normalized")

# Saved mapping, so reruns don't call Gemini
MAPPING_PATH = Path("/data/normalized/schema_mapping.csv")

# Gemini on Vertex AI; credentials come from GOOGLE_APPLICATION_CREDENTIALS
GEMINI_MODEL = "gemini-2.5-pro"
GCP_PROJECT = "trustmerge"
GCP_LOCATION = "us-central1"


# ---------------------------------------------------------------- Step 1


def load_schema(input_dir=None):
    """Load the JSON Schema, the NormalizationSpec built from it, and an empty target DataFrame."""
    print("Step 1: load target schema and normalization spec")
    input_dir = INPUT_DIR if input_dir is None else Path(input_dir)
    schema_path = input_dir / "schemamatching" / "target_schema.json"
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


# ---------------------------------------------------------------- Step 2


def load_sources(data_dir=None):
    """Load every CSV in the data folder; each one is a source named after its file."""
    print("Step 2: load source datasets")
    data_dir = INPUT_DIR / "data" if data_dir is None else Path(data_dir)
    sources = {}
    for path in sorted(data_dir.glob("*.csv")):
        df = load_csv(path)
        df.attrs["dataset_name"] = path.stem
        sources[path.stem] = df
        print(f"  {path.stem}: {len(df):,} rows, columns={list(df.columns)}")
    return sources


# ---------------------------------------------------------------- Step 3


def gemini_matcher(target_schema):
    """PyDI's LLM schema matcher on Gemini (Vertex AI); credentials come from GOOGLE_APPLICATION_CREDENTIALS."""
    # Imported here so runs with a saved mapping don't need Gemini set up
    from langchain_google_genai import ChatGoogleGenerativeAI

    return LLMBasedSchemaMatcher(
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


def match_schemas(sources, target_schema, df_target, mapping_path=None, output_dir=None):
    """Map each source's columns to the target schema: the saved mapping where it covers the source, Gemini
    for every source it does not cover. Returns the mapping; mapping.attrs["gemini_sources"] lists the sources
    Gemini mapped, and mapping.attrs["path"] the file that holds the mapping used.

    The mapping is written to <output_dir>/schema_mapping.csv when Gemini mapped a source or that is another file
    than the saved mapping; the saved mapping itself is only written when it did not exist (as before)."""
    print("Step 3: schema matching")
    mapping_path = MAPPING_PATH if mapping_path is None else Path(mapping_path)
    out_path = mapping_path if output_dir is None else Path(output_dir) / "schema_mapping.csv"
    saved = None
    if mapping_path.exists():
        print(f"  using saved mapping {mapping_path} (delete it to run Gemini again)")
        saved = pd.read_csv(mapping_path)
        covered = set(saved["source_dataset"]) if "source_dataset" in saved.columns else set(sources)
    else:
        covered = set()

    gemini_sources = [name for name in sources if name not in covered]
    parts = [] if saved is None else [saved]
    if gemini_sources:
        matcher = gemini_matcher(target_schema)
        for name in gemini_sources:
            part = matcher.match(sources[name], df_target)
            print(f"  {name}: {len(part)} columns matched by Gemini")
            parts.append(part)
    mapping = pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]
    validate_mapping(mapping, sources, df_target)

    if saved is None:
        # No saved mapping: save the new one where it is looked for next time (as before)
        mapping_path.parent.mkdir(parents=True, exist_ok=True)
        mapping.to_csv(mapping_path, index=False)
        print(f"  wrote {mapping_path}")
    written = mapping_path
    if out_path != mapping_path and (gemini_sources or saved is not None):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if gemini_sources:
            mapping.to_csv(out_path, index=False)
        else:
            shutil.copyfile(mapping_path, out_path)  # the confirmed mapping, byte for byte
        print(f"  wrote {out_path}")
        written = out_path
    elif gemini_sources and saved is not None:
        # The saved mapping is the output's mapping: add the sources Gemini mapped to it
        mapping.to_csv(mapping_path, index=False)
        print(f"  wrote {mapping_path}")
    mapping.attrs["gemini_sources"] = gemini_sources
    mapping.attrs["path"] = written
    return mapping


def validate_mapping(mapping, sources, df_target):
    """Reject stale or ambiguous mappings before they can silently drop source data."""
    required = {"source_dataset", "source_column", "target_dataset", "target_column"}
    missing = required - set(mapping.columns)
    problems = []
    if missing:
        problems.append(f"missing mapping columns: {', '.join(sorted(missing))}")
    else:
        for row in mapping.itertuples(index=False):
            if row.source_dataset not in sources:
                problems.append(f"unknown source dataset {row.source_dataset!r}")
            elif row.source_column not in sources[row.source_dataset].columns:
                problems.append(f"{row.source_dataset}: missing source column {row.source_column!r}")
            if row.target_dataset != df_target.attrs["dataset_name"]:
                problems.append(f"unknown target dataset {row.target_dataset!r}")
            if row.target_column not in df_target.columns:
                problems.append(f"unknown target column {row.target_column!r}")
        for name in sources:
            rows = mapping[mapping["source_dataset"] == name]
            if "id" not in set(rows["target_column"]):
                problems.append(f"{name}: no mapping to the required id column")
            for column in ("source_column", "target_column"):
                if rows[column].duplicated().any():
                    problems.append(f"{name}: duplicate {column} mappings")
    if problems:
        details = "; ".join(dict.fromkeys(problems))
        raise ValueError(
            f"Schema mapping does not match the current input: {details}. "
            f"Use a mapping for {INPUT_DIR}, or remove {MAPPING_PATH} to rerun Gemini."
        )


# ---------------------------------------------------------------- Step 4


def evaluate_mapping(mapping, input_dir=None):
    """Score the mapping against the gold mapping, when the input has one."""
    input_dir = INPUT_DIR if input_dir is None else Path(input_dir)
    gold_path = input_dir / "schemamatching" / "sm_mapping_gold.json"
    if not gold_path.exists():
        print("Step 4: no gold mapping, skipping evaluation")
        return

    print("Step 4: evaluate schema matching against the gold mapping")
    with open(gold_path) as f:
        gold = json.load(f)
    gold_df = pd.DataFrame(gold["mappings"] + gold.get("workflow_derived_mappings", []))

    overall = SchemaMappingEvaluator.evaluate(mapping, gold_df, complete=True)
    print(
        f"  all sources: precision={overall['precision']:.2f} recall={overall['recall']:.2f} f1={overall['f1']:.2f}"
    )
    for name in sorted(gold_df["source_dataset"].unique()):
        metrics = SchemaMappingEvaluator.evaluate(
            mapping[mapping["source_dataset"] == name],
            gold_df[gold_df["source_dataset"] == name],
            complete=True,
        )
        print(
            f"  {name}: precision={metrics['precision']:.2f} recall={metrics['recall']:.2f} f1={metrics['f1']:.2f}"
        )


# ---------------------------------------------------------------- Step 5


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


# ---------------------------------------------------------------- Step 6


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


def load_country_names(taxonomy_path):
    """Read the schema's country list: code -> official name, names to keep as is, and alternative spellings."""
    countries = pd.read_csv(taxonomy_path, keep_default_na=False)
    by_code = dict(zip(countries["Territory Code"], countries["Country Name"], strict=False))
    keep = (set(countries["Country Name"]) | set(countries["Country Short Name"])) - {""}
    variants = {
        v.lower(): name
        for v, name in zip(countries["Country Variant Name"], countries["Country Name"], strict=False)
        if v
    }
    return by_code, keep, variants


def to_country_list_name(value, by_code, keep, variants):
    """Rename a country to the list's name, e.g. "Korea, Republic of" -> "South Korea". Unknown values stay as they are."""
    if pd.isna(value):
        return value
    text = re.sub(r"\[.*?\]", "", str(value)).strip()  # drop footnotes like "[a]"
    if text in keep:
        return text
    if text.lower() in variants:
        return variants[text.lower()]
    # Look up the country code, also trying "Korea (Republic of)" as "Korea, Republic of"
    for candidate in (text, re.sub(r"^(.*) \((.*)\)$", r"\1, \2", text)):
        code = normalize_country(candidate, "alpha_2")
        if code in by_code:
            return by_code[code]
    return value


def to_json_list(value):
    """Turn one list value into JSON text, e.g. "['A', 'B']" -> '["A", "B"]' and "A" -> '["A"]'. Empty -> missing.

    Reads Python or JSON lists and values separated by ";" or "|". Commas are not split on,
    because they also appear inside single names ("Powel Crosley, Jr.").
    """
    if isinstance(value, (list, tuple, np.ndarray)):
        items = list(value)
    elif pd.isna(value) or not str(value).strip():
        return np.nan
    else:
        text = str(value).strip()
        try:
            parsed = ast.literal_eval(text) if text.startswith("[") else None
        except (ValueError, SyntaxError):
            parsed = None
        items = parsed if isinstance(parsed, list) else re.split(r"\s*[;|]\s*", text)
    items = [str(item).strip() for item in items if item is not None and str(item).strip()]
    return json.dumps(items, ensure_ascii=False) if items else np.nan


# Legal forms removed from the end of company names: the ones the target schema names (Ltd, Inc, Corp, LLC,
# SE, GmbH, AG, SARL, SAS), their long forms, and other common company legal forms. Business words such as
# Group, Holdings or Company are not legal forms, so they stay.
LEGAL_FORMS = (
    r"inc|incorporated|corp|corporation|ltd|limited|llc|plc|lp|llp|"
    r"ag|se|gmbh|kgaa|sarl|sas|sa|s\.a|nv|n\.v|bv|b\.v|spa|s\.p\.a|srl|"
    r"ab|asa|as|a/s|oy|oyj|pty|pte|bhd|berhad|tbk|pjsc|ojsc|jsc|oao|pao"
)


def strip_legal_suffix(name):
    """Remove a legal form from the end of a name, e.g. "Deutsche Börse AG" -> "Deutsche Börse"."""
    if pd.isna(name):
        return name
    name = str(name).strip()
    # A trailing note in brackets: a lowercase description, as in Wikipedia titles ("Atlantia (company)",
    # "Queen (band)"), or a short all-caps code ("CIT Group Inc (DEL)"). Case-sensitive on purpose, so
    # "Fannie Mae (Fannie Mae)" stays.
    name = re.sub(r"\s*\(([a-z][a-z ]*|[A-Z]{2,4})\)$", "", name)
    shorter = re.sub(rf"[\s,]+({LEGAL_FORMS})\.?$", "", name, flags=re.I)
    # Never leave an empty name: a name that is only a legal form ("AG") stays as it is
    if shorter != name and shorter.strip():
        # Strip "Co." in "Best Buy Co., Inc.", but preserve "& Co." as part of the name.
        name = shorter
        if not re.search(r"&\s*co\.?$", shorter, flags=re.I):
            name = re.sub(r"[\s,]+co\.?$", "", shorter, flags=re.I) or shorter
    return name.strip()


def normalize_sources(sources, spec, input_dir=None):
    """Normalize the values of every source. Runs on the target column names, so it works for any source."""
    input_dir = INPUT_DIR if input_dir is None else Path(input_dir)
    print("Step 6: normalize values")
    # Countries: PyDI writes standard ISO names ("Russian Federation"); afterwards they are renamed to the
    # schema's country list ("Russia"), which the gold uses. Without an LLM, PyDI's own list lookup only
    # keeps exact matches, so it is replaced by the renaming below.
    country_list = spec.columns["country"].taxonomy_path if "country" in spec.columns else None
    country_names = load_country_names(input_dir.parent / country_list) if country_list else None
    spec.set_column("country", country_format="name")

    # Money is not rounded: some values look like billions ("2.8"), and rounding would hide that.
    # The schema says integer, so PyDI would round; read them as decimals instead.
    for col in ["assets", "revenue"]:
        if col in spec.columns:
            spec.set_column(col, output_type="float")

    normalized = {}
    for name, df in sources.items():
        # Dates to YYYY-MM-DD
        normalize_iso_date_column(df, "founded")

        # Empty key people to missing
        if "keypeople" in df.columns:
            df["keypeople"] = df["keypeople"].apply(lambda x: x if x else np.nan)

        # Remove , from financials
        for col in ["assets", "revenue"]:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(",", "", regex=False)
                df[col] = pd.to_numeric(df[col], errors="coerce")

        # The spec's rules from the target schema: types, country names and the industry taxonomy
        # Values that can't be normalized are kept as they were
        result = transform_dataframe(
            df,
            spec,
            schema_base_path=str(input_dir.parent),  # the schema's taxonomy paths start at input/
            taxonomy_cache_dir="output",  # PyDI's industry mapping file; data/raw is read-only
        )
        df = result.dataframe

        # Write whole amounts without ".0" (3124900000000), and keep decimals as they are (2.8)
        for col in ["assets", "revenue"]:
            if col in df.columns:
                values = [int(x) if pd.notna(x) and float(x).is_integer() else x for x in df[col]]
                df[col] = pd.Series(values, index=df.index, dtype="object")

        # List columns (keypeople) as JSON lists, the same format in every row
        for col, col_spec in spec.columns.items():
            if col in df.columns and str(col_spec.output_type).startswith("list"):
                df[col] = df[col].apply(to_json_list)

        # Names without legal forms (Inc, Ltd, AG, ...), as the target schema asks
        if "name" in df.columns:
            df["name"] = df["name"].apply(strip_legal_suffix)

        if country_names and "country" in df.columns:
            df["country"] = df["country"].apply(to_country_list_name, args=country_names)

        normalized[name] = df
        print(
            f"  {name}: {result.total_transformed:,} values normalized, {result.total_failed:,} could not be and were kept as they were"
        )
    return normalized


# ---------------------------------------------------------------- Step 7


def write_sources(sources, output_dir=None):
    """Write one CSV per source: record_id, source, then the target attributes it has."""
    print("Step 7: write one CSV per source")
    output_dir = OUTPUT_DIR if output_dir is None else Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, df in sources.items():
        # The id becomes record_id
        table = df.rename(columns={"id": "record_id"})
        table.insert(1, "source", name)

        out_path = output_dir / f"{name}.csv"
        table.to_csv(out_path, index=False)
        print(f"  {name}: {len(table):,} rows, columns={list(table.columns)} -> {out_path}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="TrustMerge ingestion: schema matching and normalization")
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=INPUT_DIR,
        help="benchmark input folder with schemamatching/ (default %(default)s)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="source CSVs and their <name>_metadata.json (default <input-dir>/data)",
    )
    parser.add_argument(
        "--mapping", type=Path, default=MAPPING_PATH, help="saved schema mapping (default %(default)s)"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help="where the normalized sources go (default %(default)s)",
    )
    args = parser.parse_args(argv)
    if args.data_dir is None:
        args.data_dir = args.input_dir / "data"
    # Absolute, so the manifest can name every file relative to the folder they share
    for name in ("input_dir", "data_dir", "mapping", "output_dir"):
        setattr(args, name, getattr(args, name).resolve())
    return args


def main(argv=None):
    args = parse_args(argv)
    # Fail early with a clear message if data/ wasn't mounted
    assert args.input_dir.exists(), f"Input folder not found: {args.input_dir} (is data/ mounted at /data?)"

    target_schema, spec, df_target = load_schema(args.input_dir)
    sources = load_sources(args.data_dir)
    mapping = match_schemas(sources, target_schema, df_target, args.mapping, args.output_dir)
    # Cached: no source needed Gemini. Otherwise the mapping is an output of this run, with Gemini's model
    mapping_cached = not mapping.attrs["gemini_sources"]
    evaluate_mapping(mapping, args.input_dir)
    translated = translate_sources(sources, mapping, df_target)
    normalized = normalize_sources(translated, spec, args.input_dir)
    write_sources(normalized, args.output_dir)
    versioning.write_versioning(
        # Manifest paths are relative to the folder all of these share: /data for the defaults, as before
        data_dir=Path(os.path.commonpath([args.input_dir, args.data_dir, args.output_dir, args.mapping])),
        input_dir=args.input_dir,
        sources_dir=args.data_dir,
        output_dir=args.output_dir,
        mapping_path=args.mapping if mapping_cached else mapping.attrs["path"],
        mapping_cached=mapping_cached,
        gemini_model=GEMINI_MODEL,
        target_schema=target_schema,
        source_names=list(normalized),
    )


# Run only when called as `python cli.py`, not on import
if __name__ == "__main__":
    main()
