"""TrustMerge matching:

    python cli.py [--normalized-dir DIR] [--schema FILE] [--cutoff 0.01] [--min-training-pairs 100]
                  [--borrowed-cutoff 0.5] [--match-share 1] [--out-dir DIR]

    Step 1: read the attribute types from the target schema
    Step 2: load every normalized CSV; each one is a source
    Step 3: for each pair of sources, build Splink settings from the shared columns
    Step 4: train each pair's model without labels and score the candidate pairs; a pair counts as trained only
            if Splink raised no error, both training passes saw at least --min-training-pairs pairs, and no
            comparison level was left untrained (0 turns the size checks off). A pair that is not trained (a
            source too small, like a pasted excerpt) borrows a model trained in this run: the donor's weights
            as they are, a starting chance of --match-share / the larger table's size, and --borrowed-cutoff
    Step 5: keep pairs at or above --cutoff, then one-to-one cleanup (PyDI) [from MaDI P1]
    Step 6: join the links into clusters (connected components) [from MaDI P1]; a borrowed link that would put two
            records of one source into one company is dropped
    Step 7: write pairs.csv, membership.csv, metrics.json, manifest.json

Nothing here knows the sources: every CSV in --normalized-dir is a source, named after its file, and what
to compare comes from the column types in target_schema.json. No labels and no LLM are used.

Comments marked [from MaDI P1] copy MaDI-Bench's human-designed PyDI pipeline; everything else is ours.

Outputs (team guide 5.3 and 5.4; fusion reads both with --clusters pipeline):
    /data/matching/pairs.csv        record_id_l, record_id_r, match_probability (pairs scored >= MIN_PAIR_PROBABILITY)
    /data/matching/membership.csv   record_id, source, cluster_id (every record once; unmatched records alone)
    /data/matching/metrics.json     per pair: shared columns, comparisons, blocking, cutoff, links kept, and how
                                    it was trained (mode, training pairs, untrained levels, prior, reason)
    /data/matching/models/          each pair's trained Splink model, for inspecting the learned weights
    /data/matching/manifest.json    versions, parameters and the sha256 of every file read and written
"""

import argparse
import copy
import hashlib
import itertools
import json
import logging
import os
import re
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import networkx as nx
import pandas as pd
import splink.comparison_level_library as cll
from PyDI.entitymatching import GreedyOneToOneMatchingAlgorithm
from splink import DuckDBAPI, Linker, SettingsCreator, block_on
from splink.blocking_analysis import count_comparisons_from_blocking_rule
from splink.internals.exceptions import SplinkException
from splink.comparison_library import CustomComparison

# This script's own logger; its lines go to the screen and to run.log
log = logging.getLogger("matching")

# The repo's data/ folder is mounted at /data (data/raw read-only)
NORMALIZED_DIR = Path("/data/normalized")
OUTPUT_DIR = Path("/data/matching")
SCHEMA_PATH = Path("/data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json")

# Files in the normalized folder that aren't sources
NOT_SOURCES = {"schema_mapping.csv"}

# Link pairs Splink rates at least 1% likely to match; chosen on MaDI's validation pairs (change with --cutoff)
DEFAULT_CUTOFF = 0.01
# Column to block on: records are compared only if they share a word in it
BLOCK_COL = "name"
# Pairs scored below this are left out of pairs.csv (they would be millions of near-zero rows)
MIN_PAIR_PROBABILITY = 0.01
# Pairs used to estimate how often non-matches agree by chance (Splink's u values). Above the
# number of possible pairs (about 20 million for Companies), Splink uses all of them instead of a
# random sample, so every run gives the same output
U_SAMPLE_PAIRS = 100_000_000
# Random seed, only used if Splink ever has to sample
SEED = 0
# Fewest record pairs each training pass must see for a pair's model to count as trained. Splink asks for "at
# least a few hundred"; the benchmark's pairs see 312 to 7,750 (change with --min-training-pairs; 0 turns the size
# checks off)
DEFAULT_MIN_TRAINING_PAIRS = 100
# A pair that borrows another pair's model links only pairs at or above this: the borrowed weights describe other
# sources and the starting chance is an upper bound, so the trained pairs' 0.01 would link made-up companies to real
# ones (change with --borrowed-cutoff)
DEFAULT_BORROWED_CUTOFF = 0.5
# Share of the new source's records expected in the other source, for a borrowed pair's starting chance
DEFAULT_MATCH_SHARE = 1.0


# ---------------------------------------------------------------- Step 1


def load_attribute_kinds(schema_path):
    """target attribute -> how to compare it, read from the JSON Schema types."""
    log.info("Step 1: read attribute types from %s", schema_path)
    schema = json.loads(Path(schema_path).read_text())
    kinds = {}
    for name, prop in schema.get("properties", {}).items():
        if name == "id":
            continue
        # Lists (keypeople)
        if prop.get("type") == "array":
            kinds[name] = "list"
        # Numbers (assets, revenue)
        elif prop.get("type") in ("integer", "number"):
            kinds[name] = "number"
        # Dates (founded)
        elif prop.get("format") == "date":
            kinds[name] = "date"
        # Fixed values (country, industry)
        elif "x-pydi-taxonomy" in prop or "enum" in prop or prop.get("format") == "country-name":
            kinds[name] = "category"
        # Free text (name, city)
        else:
            kinds[name] = "text"
    log.info("  %s", kinds)
    return kinds


# ---------------------------------------------------------------- Step 2


def words(value):
    """Lowercase words of 2+ letters, punctuation removed: 'Gannett Co.' -> ['gannett', 'co'].

    [from MaDI P1] the same word rules as PyDI's TokenBlocker."""
    return [w for w in re.sub(r"[^\w\s]|_", " ", str(value).lower()).split() if len(w) >= 2]


def parse_list(value):
    """keypeople is a JSON list in the normalized tables; lowercase each name for comparison."""
    try:
        items = json.loads(value)
    except (TypeError, ValueError):
        return None
    items = [" ".join(words(x)) for x in items if str(x).strip()] if isinstance(items, list) else []
    return items or None


def prepare(df, kinds):
    """Add the derived columns Splink compares: cleaned text, word lists, years, numbers and lists."""
    out = pd.DataFrame({"unique_id": df["record_id"], "source": df["source"]})
    for col in df.columns:
        # Columns not in the schema are skipped
        kind = kinds.get(col)
        # Blanks become missing, so Splink treats them as unknown, not a mismatch
        raw = df[col].where(df[col].str.strip() != "")
        # Text: cleaned string plus its word list
        if kind == "text":
            out[col] = raw.map(lambda v: " ".join(words(v)) if isinstance(v, str) else None)
            out[f"{col}_words"] = raw.map(lambda v: words(v) or None if isinstance(v, str) else None)
        elif kind == "category":
            out[col] = raw.str.lower().str.strip()
        # Date: year only
        elif kind == "date":
            out[col] = pd.to_numeric(raw.str[:4], errors="coerce").astype("Int64")
        elif kind == "number":
            out[col] = pd.to_numeric(raw, errors="coerce")
        elif kind == "list":
            out[col] = raw.map(parse_list)
    return out


def load_sources(normalized_dir, kinds):
    """Load every CSV in the normalized folder; each one is a source named after its file."""
    log.info("Step 2: load normalized sources from %s", normalized_dir)
    # raw: CSVs as read; prepared: cleaned columns for Splink
    raw, prepared = {}, {}
    for path in sorted(Path(normalized_dir).glob("*.csv")):
        if path.name in NOT_SOURCES:
            continue
        # All text, so IDs like "007" stay as they are
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        if not {"record_id", "source"} <= set(df.columns):
            log.warning("  skipping %s: no record_id/source columns", path.name)
            continue
        # Matching and fusion look records up by record_id, so it must be unique
        assert df["record_id"].is_unique, f"{path.name}: record_id is not unique"
        raw[path.stem] = df
        # The file name is the source name everywhere below
        prepared[path.stem] = prepare(df, kinds).assign(source=path.stem)
        log.info("  %s: %d records, attributes %s", path.stem, len(df),
                 [c for c in df.columns if c in kinds])
    if len(raw) < 2:
        raise ValueError(f"need at least two sources in {normalized_dir}, found {sorted(raw)}")
    return raw, prepared


# ---------------------------------------------------------------- Step 3


def comparison(col, kind):
    """Splink comparison levels for one column, chosen by its schema type (most to least similar)."""
    # [from MaDI P1] names compared by word overlap and spelling similarity; P1 summed them with fixed
    # weights, Splink learns them. The thresholds (0.6, 0.88, 1/5/10%, 2 years) are ours
    # Shared words / all distinct words
    word_jaccard = (f'len(list_intersect("{col}_words_l", "{col}_words_r")) / '
                    f'len(list_distinct(list_concat("{col}_words_l", "{col}_words_r")))')
    # Splink uses the first level that's true for a pair and learns a weight for each
    levels = {
        # exact, most words shared, close spelling, any shared word
        "text": [cll.ExactMatchLevel(col),
                 cll.CustomLevel(f"{word_jaccard} >= 0.6", label_for_charts="word Jaccard >= 0.6"),
                 cll.JaroWinklerLevel(col, 0.88),
                 cll.CustomLevel(f"{word_jaccard} > 0", label_for_charts="any shared word")],
        # same value
        "category": [cll.ExactMatchLevel(col)],
        # same year; within 2 years
        "date": [cll.ExactMatchLevel(col), cll.AbsoluteDifferenceLevel(col, 2)],
        # within 1%, 5%, 10%
        "number": [cll.PercentageDifferenceLevel(col, p) for p in (0.01, 0.05, 0.10)],
        # at least one item in common
        "list": [cll.ArrayIntersectLevel(col, 1)],
    }[kind]
    # Plus "missing" first (no evidence) and "else" last (evidence against)
    return CustomComparison(output_column_name=col,
                            comparison_levels=[cll.NullLevel(col), *levels, cll.ElseLevel()])


def coverage(df, col):
    """Share of records with a value in this column (0 to 1)."""
    return df[col].notna().mean()


def shared_columns(left, right, kinds):
    """Columns both sources have and fill in, in schema order."""
    return [c for c in kinds if c in left.columns and c in right.columns
            and coverage(left, c) > 0 and coverage(right, c) > 0]


def build_pair_settings(left, right, kinds):
    """Comparisons and blocking for one pair of sources, chosen from the columns both of them have."""
    shared = shared_columns(left, right, kinds)
    # [from MaDI P1] block on the name column, which every source must have
    if BLOCK_COL not in shared:
        raise ValueError(f"both sources need a filled-in {BLOCK_COL!r} column to block on")

    comparisons = [comparison(c, kinds[c]) for c in shared]
    # A second column to block on during training, so EM can also learn the block column's weights
    categories = [c for c in shared if kinds[c] == "category"]
    train_col = max(categories, key=lambda c: min(coverage(left, c), coverage(right, c))) if categories else None
    return {"shared": shared, "block_col": BLOCK_COL, "train_col": train_col,
            "comparisons": comparisons}


# ---------------------------------------------------------------- Step 4


def quiet_splink():
    """Splink logs every training step at INFO; keep only its warnings."""
    for name in list(logging.root.manager.loggerDict):
        if name.startswith("splink"):
            logging.getLogger(name).setLevel(logging.WARNING)


class TrainingRefused(Exception):
    """Splink would not train a pair's model: a training block with no pairs, or estimates it rejects."""


def train_and_score(a, b, left, right, kinds):
    """Fit one Splink model for the pair (a, b) without labels and score every candidate pair."""
    settings = build_pair_settings(left, right, kinds)
    block = settings["block_col"]
    log.info("Step 3: %s-%s compares %s, blocks on shared %s words", a, b, settings["shared"], block)
    # First three letters, a tighter key for unsupervised training (see below)
    for df in (left, right):
        df[f"{block}_prefix"] = df[block].str[:3]
    # Splink stacks the two tables, so both keep exactly the same columns: the ones this pair compares
    keep = ["unique_id", "source", *settings["shared"], f"{block}_prefix"]
    keep += [f"{c}_words" for c in settings["shared"] if kinds[c] == "text"]
    left, right = left[keep], right[keep]

    # [from MaDI P1] compare two records if they share any word, as PyDI's TokenBlocker does
    blocking = block_on(f"{block}_words", arrays_to_explode=[f"{block}_words"])
    # One Splink model per pair, run on DuckDB (in-memory, no setup)
    linker = Linker(
        [left, right],
        SettingsCreator(
            # Only compare across the two sources
            link_type="link_only",
            unique_id_column_name="unique_id",
            source_dataset_column_name="source",
            comparisons=settings["comparisons"],
            blocking_rules_to_generate_predictions=[blocking],
            retain_intermediate_calculation_columns=False,
        ),
        db_api=DuckDBAPI(),
        input_table_aliases=[a, b],
    )

    # How many pairs each training pass below will see, to judge afterwards whether the model is worth using
    rules = [block_on(block)] + ([block_on(settings["train_col"], f"{block}_prefix")] if settings["train_col"] else [])
    counts = [count_comparisons_from_blocking_rule(
        table_or_tables=[left, right], blocking_rule=rule, link_type="link_only", db_api=DuckDBAPI(),
        unique_id_column_name="unique_id", source_dataset_column_name="source",
    )["number_of_comparisons_to_be_scored_post_filter_conditions"] for rule in rules]
    training_pairs = [int(n) for n in counts] + ([] if settings["train_col"] else [None])

    log.info("Step 4: train %s-%s", a, b)
    # Only Splink's own training calls are guarded: their refusal (SplinkException, or a ValueError from its
    # estimates) means "too small to train"; any other error, here or elsewhere, stops the run
    try:
        # How likely two random records are the same entity, from pairs with an identical identifier
        linker.training.estimate_probability_two_random_records_match([block_on(block)], recall=0.7)
        # How often non-matches agree by chance (u values), from random pairs
        linker.training.estimate_u_using_random_sampling(max_pairs=U_SAMPLE_PAIRS, seed=SEED)
        # How often true matches agree (m values), by EM. It runs twice: blocked on identical identifiers
        # (learns the other columns), then on the same category plus the identifier's first letters (learns
        # the identifier; a category alone, like country, gives mostly non-matches and EM learns nonsense)
        linker.training.estimate_parameters_using_expectation_maximisation(block_on(block))
        if settings["train_col"]:
            linker.training.estimate_parameters_using_expectation_maximisation(
                block_on(settings["train_col"], f"{block}_prefix"))
    except (SplinkException, ValueError) as e:
        raise TrainingRefused(f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}".rstrip(": ")) from e

    # Score every candidate pair
    scored = linker.inference.predict(threshold_match_probability=MIN_PAIR_PROBABILITY).as_pandas_dataframe()
    # Keep the left record from source a, whichever way round Splink returned it
    flip = scored["source_l"] != a
    pairs = pd.DataFrame({
        "id1": scored["unique_id_l"].where(~flip, scored["unique_id_r"]),
        "id2": scored["unique_id_r"].where(~flip, scored["unique_id_l"]),
        "score": scored["match_probability"].astype(float),
    })
    # Splink returns pairs in no fixed order; fix it, so ties in the one-to-one step break the same way every run
    pairs = pairs.sort_values(["score", "id1", "id2"], ascending=[False, True, True], ignore_index=True)
    log.info("  %d pairs scored >= %s", len(pairs), MIN_PAIR_PROBABILITY)
    model = linker.misc.save_model_to_json()
    info = {"compared_columns": settings["shared"], "blocking_column": block,
            "candidate_pairs_written": len(pairs), "training_pairs": training_pairs,
            "untrained_levels": untrained_levels(model), "prior": model["probability_two_random_records_match"]}
    return pairs, linker, info


def untrained_levels(model):
    """Comparison levels training never estimated: non-null levels without an m or u value in the saved model."""
    return sum(1 for comparison in model["comparisons"] for level in comparison["comparison_levels"]
               if not level.get("is_null_level") and ("m_probability" not in level or "u_probability" not in level))


def training_verdict(training_pairs, untrained, error, min_pairs):
    """None when a pair's model counts as trained, else the reason it does not. min_pairs 0: size checks off."""
    if error:
        return f"Splink stopped: {error}"
    if min_pairs > 0:
        for number, n in enumerate(training_pairs or [], start=1):
            if n is not None and n < min_pairs:
                return f"training pass {number} saw {n} pairs (fewer than {min_pairs})"
        if untrained:
            return f"{untrained} comparison levels untrained"
    return None


def choose_donor(shared, trained):
    """The trained pair whose model compares the most of these shared columns; ties go to the first by name."""
    return min(trained, key=lambda name: (-len(set(shared) & set(trained[name])), name))


def borrowed_prior(n_left, n_right, share):
    """A borrowed pair's chance that two random records match: Splink's expected matches / (n_left * n_right),
    with share * min(n_left, n_right) matches expected (each record matches at most one record)."""
    return share / max(n_left, n_right)


def score_with_model(a, b, left, right, kinds, model):
    """Score the pair (a, b) with another pair's trained model, used as it is (no weights re-estimated)."""
    compared = [c["output_column_name"] for c in model["comparisons"]]
    keep = ["unique_id", "source", *compared, *(f"{c}_words" for c in compared if kinds[c] == "text")]
    tables = []
    for df in (left, right):
        df = df.copy()
        for col in keep:
            if col not in df.columns:
                df[col] = None  # a column the source lacks lands on the comparison's "missing" level: no evidence
        tables.append(df[keep])
    linker = Linker(tables, model, db_api=DuckDBAPI(), input_table_aliases=[a, b])
    scored = linker.inference.predict(threshold_match_probability=MIN_PAIR_PROBABILITY).as_pandas_dataframe()
    flip = scored["source_l"] != a
    pairs = pd.DataFrame({
        "id1": scored["unique_id_l"].where(~flip, scored["unique_id_r"]),
        "id2": scored["unique_id_r"].where(~flip, scored["unique_id_l"]),
        "score": scored["match_probability"].astype(float),
    })
    pairs = pairs.sort_values(["score", "id1", "id2"], ascending=[False, True, True], ignore_index=True)
    return pairs, linker


def add_borrowed_links(raw, trained_links, borrowed_links):
    """Borrowed links that keep every company to at most one record per source, strongest first.

    Companies are the clusters the trained links make; a borrowed link that would join two companies sharing a
    source is dropped. Returns the accepted links and the number dropped per pair."""
    source = {rid: s for s, df in raw.items() for rid in df["record_id"]}
    graph = nx.Graph()
    graph.add_nodes_from(source)
    graph.add_edges_from(zip(trained_links["id1"], trained_links["id2"]))
    components = list(nx.connected_components(graph))
    company = {rid: i for i, ids in enumerate(components) for rid in ids}
    sources = {i: {source[r] for r in ids} for i, ids in enumerate(components)}
    parent: dict[int, int] = {}

    def root(i):
        while parent.get(i, i) != i:
            i = parent[i]
        return i

    accepted, dropped = [], Counter()
    ordered = borrowed_links.sort_values(["score", "id1", "id2"], ascending=[False, True, True])
    for link in ordered.itertuples(index=False):
        x, y = root(company[link.id1]), root(company[link.id2])
        if x != y and sources[x] & sources[y]:
            dropped[link.pair] += 1
            continue
        if x != y:
            parent[y] = x
            sources[x] |= sources[y]
        accepted.append(link)
    return pd.DataFrame(accepted, columns=borrowed_links.columns), dict(dropped)


def has_names(df):
    """Whether any record of a source has a name to block on."""
    return BLOCK_COL in df.columns and bool(df[BLOCK_COL].notna().any())


# ---------------------------------------------------------------- Step 5


def one_to_one(pairs, cutoff):
    """PyDI's greedy one-to-one cleanup on the pairs at or above the cutoff. [from MaDI P1]"""
    # PyDI expects a "notes" column
    kept = pairs[pairs["score"] >= cutoff].assign(notes="")
    if kept.empty:
        return kept
    # Strongest first; each record keeps only its best link
    return GreedyOneToOneMatchingAlgorithm().cluster(kept)


# ---------------------------------------------------------------- Step 6


def build_clusters(raw, kept_pairs):
    """Join the kept links into clusters: records connected by any chain of links share a cluster.

    [from MaDI P1] connected components, as PyDI's build_record_groups_from_correspondences does."""
    members = pd.concat([df[["record_id", "source"]] for df in raw.values()], ignore_index=True)
    graph = nx.Graph()
    # Every record is a node, so unlinked records become clusters of one
    graph.add_nodes_from(members["record_id"])
    graph.add_edges_from(zip(kept_pairs["id1"], kept_pairs["id2"]))
    # Cluster IDs numbered by each cluster's smallest record_id, so reruns give the same IDs
    clusters = sorted(sorted(c) for c in nx.connected_components(graph))
    cluster_of = {rid: f"c{i:05d}" for i, c in enumerate(clusters) for rid in c}
    members["cluster_id"] = members["record_id"].map(cluster_of)
    log.info("Step 6: %d records in %d clusters (%d multi-record)",
             len(members), len(clusters), sum(len(c) > 1 for c in clusters))
    return members.sort_values(["cluster_id", "source", "record_id"])[["record_id", "source", "cluster_id"]]


# ---------------------------------------------------------------- Step 7


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_outputs(out_dir, all_pairs, membership, metrics, linkers, inputs, cutoff, settings=None):
    """Write every output file into out_dir (default /data/matching)."""
    out_dir = Path(out_dir)
    (out_dir / "models").mkdir(parents=True, exist_ok=True)
    # pairs.csv, with the column names fusion expects
    pairs = all_pairs.rename(columns={"id1": "record_id_l", "id2": "record_id_r", "score": "match_probability"})
    pairs["match_probability"] = pairs["match_probability"].round(6)
    pairs = pairs.sort_values(["record_id_l", "record_id_r"])
    pairs.to_csv(out_dir / "pairs.csv", index=False)
    membership.to_csv(out_dir / "membership.csv", index=False)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n")
    for name, linker in linkers.items():
        linker.misc.save_model_to_json(str(out_dir / "models" / f"{name}.json"), overwrite=True)

    # manifest.json: versions, settings and file hashes, to trace a result back
    outputs = [out_dir / "pairs.csv", out_dir / "membership.csv", out_dir / "metrics.json"]
    manifest = {
        "container": "matching",
        "git_sha": os.environ.get("GIT_SHA", ""),
        "versions": {p: version(p) for p in ("splink", "duckdb", "uma-pydi", "pandas")},
        # Every setting that decides which links are made (settings: --min-training-pairs, --borrowed-cutoff,
        # --match-share)
        "params": {"cutoff": cutoff, "min_pair_probability": MIN_PAIR_PROBABILITY,
                   "u_sample_pairs": U_SAMPLE_PAIRS, "seed": SEED, **(settings or {})},
        "inputs": {str(p): sha256(p) for p in inputs},
        "outputs": {str(p): sha256(p) for p in outputs},
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    log.info("Step 7: wrote %s", ", ".join(p.name for p in outputs + [out_dir / "manifest.json"]))


# ---------------------------------------------------------------- main


def share_value(text):
    """A number in (0, 1], for argparse."""
    value = float(text)
    if not 0 < value <= 1:
        raise argparse.ArgumentTypeError(f"must be above 0 and at most 1, got {text}")
    return value


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--normalized-dir", default=str(NORMALIZED_DIR))
    ap.add_argument("--schema", default=str(SCHEMA_PATH), help="target_schema.json with the attribute types")
    ap.add_argument("--cutoff", type=float, default=DEFAULT_CUTOFF,
                    help="link pairs at or above this match probability (default %(default)s)")
    ap.add_argument("--min-training-pairs", type=int, default=DEFAULT_MIN_TRAINING_PAIRS,
                    help="fewest pairs each training pass must see for a pair to count as trained; 0 turns the "
                         "size checks off (default %(default)s)")
    ap.add_argument("--borrowed-cutoff", type=share_value, default=DEFAULT_BORROWED_CUTOFF,
                    help="link pairs scored with a borrowed model at or above this (default %(default)s)")
    ap.add_argument("--match-share", type=share_value, default=DEFAULT_MATCH_SHARE,
                    help="share of a borrowing source's records expected in the other source (default %(default)s)")
    ap.add_argument("--out-dir", default=str(OUTPUT_DIR))
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Log to the screen and run.log
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(out_dir / "run.log", mode="w"), logging.StreamHandler()],
                        force=True)
    # PyDI and Splink log every step; keep their warnings, and this script's INFO lines
    logging.getLogger().setLevel(logging.WARNING)
    log.setLevel(logging.INFO)
    quiet_splink()

    # Steps 1 and 2
    schema_path = Path(args.schema)
    kinds = load_attribute_kinds(schema_path)
    raw, prepared = load_sources(args.normalized_dir, kinds)

    # Steps 3 and 4, once per pair of sources
    scored, linkers, metrics = {}, {}, {}
    for a, b in itertools.combinations(sorted(raw), 2):
        name = f"{a}__{b}"
        if not (has_names(prepared[a]) and has_names(prepared[b])):
            side = a if not has_names(prepared[a]) else b
            metrics[name] = {"mode": "skipped", "reason": f"{side} has no record with a name",
                             "training_pairs": None, "untrained_levels": None, "prior": None}
            log.warning("Step 4: %s skipped: %s", name, metrics[name]["reason"])
            continue
        try:
            pairs, linker, info = train_and_score(a, b, prepared[a].copy(), prepared[b].copy(), kinds)
            error = None
        except TrainingRefused as e:
            log.warning("Step 4: %s: Splink could not train", name, exc_info=True)
            pairs, linker, info = None, None, {"training_pairs": None, "untrained_levels": None, "prior": None}
            error = str(e)
        reason = training_verdict(info["training_pairs"], info["untrained_levels"], error, args.min_training_pairs)
        metrics[name] = {**info, "mode": "trained" if reason is None else "untrained", "reason": reason}
        if reason is None:
            scored[(a, b)], linkers[name] = pairs, linker
        else:
            log.warning("Step 4: %s not trained: %s", name, reason)
    if not scored:
        raise ValueError("no pair of sources could be trained: "
                         + "; ".join(f"{name}: {m['reason']}" for name, m in metrics.items()))
    trained = {name: metrics[name]["compared_columns"] for name in linkers}

    # Step 5, trained pairs
    kept = []
    for (a, b), pairs in scored.items():
        clean = one_to_one(pairs, args.cutoff)
        metrics[f"{a}__{b}"].update(cutoff=args.cutoff, links_after_one_to_one=len(clean))
        log.info("Step 5: %s-%s keeps %d links at cutoff %s", a, b, len(clean), args.cutoff)
        kept.append(clean[["id1", "id2", "score"]])
    trained_links = pd.concat(kept, ignore_index=True)

    # Steps 4 and 5 again for the pairs that could not be trained: they borrow a trained pair's model
    borrowed = []
    for name, m in list(metrics.items()):
        if m["mode"] != "untrained":
            continue
        a, b = name.split("__")
        donor = choose_donor(shared_columns(prepared[a], prepared[b], kinds), trained)
        model = copy.deepcopy(linkers[donor].misc.save_model_to_json())
        prior = borrowed_prior(len(prepared[a]), len(prepared[b]), args.match_share)
        model["probability_two_random_records_match"] = prior
        pairs, linker = score_with_model(a, b, prepared[a].copy(), prepared[b].copy(), kinds, model)
        clean = one_to_one(pairs, args.borrowed_cutoff)
        scored[(a, b)], linkers[name] = pairs, linker
        m.update(mode="borrowed", borrowed_from=donor, prior=prior, cutoff=args.borrowed_cutoff,
                 compared_columns=trained[donor], candidate_pairs_written=len(pairs),
                 links_after_one_to_one=len(clean))
        log.info("Step 5: %s borrows %s's model and keeps %d links at cutoff %s", name, donor, len(clean),
                 args.borrowed_cutoff)
        borrowed.append(clean[["id1", "id2", "score"]].assign(pair=name))
    links = trained_links
    if borrowed:
        accepted, dropped = add_borrowed_links(raw, trained_links, pd.concat(borrowed, ignore_index=True))
        for name, m in metrics.items():
            if m["mode"] == "borrowed":
                m["borrowed_links_dropped"] = dropped.get(name, 0)
        if not accepted.empty:
            links = pd.concat([trained_links, accepted[["id1", "id2", "score"]]], ignore_index=True)
    # Step 6
    membership = build_clusters(raw, links)

    # Step 7
    inputs = [schema_path] + [Path(args.normalized_dir) / f"{s}.csv" for s in raw]
    write_outputs(out_dir, pd.concat(scored.values(), ignore_index=True), membership, metrics, linkers,
                  inputs, args.cutoff, {"min_training_pairs": args.min_training_pairs,
                                        "borrowed_cutoff": args.borrowed_cutoff, "match_share": args.match_share})


if __name__ == "__main__":
    main()
