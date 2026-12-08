"""TrustMerge matching, in three stages that can run one at a time:

    python cli.py block    [options]   Steps 1-3: load sources, list candidate pairs  -> candidates.parquet
    python cli.py score    [options]   Step 4:    train Splink, score the candidates   -> pairs.csv, models/
    python cli.py cluster  [options]   Steps 5-7: one-to-one links, then clusters      -> membership.csv, metrics.json
    python cli.py [all]    [options]   all three in order (what Compose runs)
    python cli.py merge    [options]   Steps 5-7 on the chunk runs of one upload (--chunk-dirs)  -> membership.csv, pairs.csv

    Step 1: read the attribute types from the target schema
    Step 2: load every normalized CSV; each one is a source
    Step 3: for each pair of sources, list candidate pairs: records whose names share a word [from MaDI P1]
    Step 4: train each pair's Splink model without labels and score its candidates. A pair counts as trained only
            if Splink raised no error, both training passes saw at least --min-training-pairs pairs, and no
            comparison level was left untrained (0 turns both checks off). A pair that is not trained (a
            source too small, like an uploaded excerpt) borrows a model trained in this run: the donor's weights
            as they are and a starting chance of --match-share / the larger table's size
    Step 5: keep pairs at or above --cutoff (a borrowed pair: --borrowed-cutoff), then one-to-one cleanup (PyDI)
            [from MaDI P1]
    Step 6: add the links strongest first (trained before borrowed) and drop one that would put two records of one
            source into one cluster, then join the rest into clusters (connected components) [from MaDI P1]
    Step 7: write membership.csv, metrics.json, manifest.json

Each stage reads the previous stage's files from --out-dir, so a change to scoring reruns only `score` and
`cluster`, and a stricter cutoff reruns only `cluster` (seconds, no retraining). block.json and score.json record the
sha256 of the schema and every source; if one changed since, the next stage stops and says what to rerun.

Nothing here knows the sources: every CSV in --normalized-dir is a source, named after its file, and what to
compare comes from the column types in target_schema.json. No labels and no LLM are used to match. If MaDI's
labelled validation pairs are present (--labels-dir), each stage also prints how many true pairs it kept: a
read-only check that never feeds back into matching.

Comments marked [from MaDI P1] copy MaDI-Bench's human-designed PyDI pipeline; everything else is ours.

Outputs in --out-dir (fusion reads membership.csv and pairs.csv with --clusters pipeline):
    candidates.parquet   record_id_l, record_id_r              every pair that shares a name word      (block)
    pairs.csv        record_id_l, record_id_r, match_probability   candidates scored >= --cutoff   (score)
    models/          the Splink model that scored each pair, to inspect its weights (borrowed: the   (score)
                     donor's, with the borrowed prior)
    membership.csv   record_id, source, cluster_id         every record once; unlinked ones alone  (cluster)
    metrics.json     per pair: columns, candidates, category weights, how it was trained (mode, training pairs,
                     untrained levels, prior, reason, donor), links; plus the label checks            (cluster)
    manifest.json    versions, parameters and the sha256 of every file read and written            (cluster)
    block.json, score.json   each stage's own report, which cluster gathers into metrics.json
    run.log          the log of every stage since the last `all`

Saved models (--model-store DIR, on Vertex AI gs://trustmerge-models/matching): `score` keeps each pair's trained
model in DIR/<a>__<b>/<key>/ (model.json, meta.json). The key is the sha256 of everything training depends on: both
sources' normalized files, the schema, the training settings, the Splink and DuckDB versions and MODEL_FORMAT. When a
model with that key is in the store, the pair is scored with it and not trained again (the same pairs.csv, about 6
seconds instead of 50 for the benchmark); otherwise the pair is trained and its model saved. So adding a source
trains only its new pairs, and changing one source retrains only the pairs it is in. --retrain trains every pair
and overwrites its saved model. Only models that pass the training checks are saved; borrowed models are not.
With --wandb, each newly saved model is also logged to W&B as the artifact matching-model-<a>__<b> (tracking.py).

Merging chunks (`merge --chunk-dirs A B ... --added-source upload`): a big upload is matched in chunks, each a run of `all`
on the benchmark sources plus some of the upload's records. `merge` pools the chunks' links and runs steps 5-7 on them
once, with the same code as `all`, so a benchmark record that two chunks link to is settled like any other conflict.
It writes membership.csv, pairs.csv, jev_pairs.csv (only with Jev), metrics.json, manifest.json and merge.json.

Training in parallel (--workers N; 0 for one per pair, at most one per CPU and per 8 GiB of memory): `score` trains
up to N pairs at once, each in its own process with its own DuckDB. The models and every output are the same as one at a time; only the time and the memory change
(each large pair peaks at about 8 GiB). The Agent Platform pipelines use 0 on a 16-CPU, 32 GB step.
"""

import argparse
import copy
import glob
import hashlib
import inspect
import itertools
import json
import logging
import multiprocessing
import os
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

import duckdb
import networkx as nx
import pandas as pd
import splink.comparison_level_library as cll
from splink import DuckDBAPI, Linker, SettingsCreator, block_on
from splink.blocking_analysis import count_comparisons_from_blocking_rule
from splink.comparison_library import CustomComparison
from splink.internals.exceptions import SplinkException

# This script's own logger; its lines go to the screen and to run.log
log = logging.getLogger("matching")

# The repo's data/ folder is mounted at /data (data/raw read-only)
NORMALIZED_DIR = Path("/data/normalized")
OUTPUT_DIR = Path("/data/matching")
MADI_INPUT = Path("/data/raw/madi/use cases/companies/base/input")
SCHEMA_PATH = MADI_INPUT / "schemamatching/target_schema.json"
# MaDI's labelled pairs (id1, id2, label; no header). Only the validation files are read, and only for the checks
LABELS_DIR = MADI_INPUT / "entitymatching"
LABEL_FILES = "*_val.csv"

# Files in the normalized folder that aren't sources
NOT_SOURCES = {"schema_mapping.csv"}

# One setting decides both which scored pairs are kept (pairs.csv) and which can become links (one-to-one).
# `cluster` may use a higher cutoff than `score` did, but not a lower one: those pairs were never written
DEFAULT_CUTOFF = 0.001
# Column to block on: records are compared only if they share a word in it
BLOCK_COL = "name"
# A category's weights are measured on cross-source pairs with identical names (step 4), if there are at least this many
MIN_SAME_NAME_PAIRS = 30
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
# sources and the starting chance is an upper bound, so the trained pairs' cutoff would link made-up companies to
# real ones (change with --borrowed-cutoff)
DEFAULT_BORROWED_CUTOFF = 0.5
# Share of the new source's records expected in the other source, for a borrowed pair's starting chance
DEFAULT_MATCH_SHARE = 1.0
# merge: Jev's pairs link at or above this probability (provisional: not yet chosen on validation labels)
DEFAULT_JEV_CUTOFF = 0.5
# merge: two chunks' scores for one benchmark pair may differ by this much (the last digit of a rounded score)
BENCHMARK_TOLERANCE = 1e-6
# Part of every saved model's key: raise it when a change to the comparisons or the training (step 4's code, not its
# settings) makes models saved before it describe a different model
MODEL_FORMAT = 1
# The sha256 of the code a saved model depends on (training_code_sha256). tests/integration/test_model_store.py fails when that
# code changes, so whoever changes it decides: raise MODEL_FORMAT if saved models no longer fit, then update this
# (a comment or a rename only needs this updated). Not part of the key, so such edits don't retrain every pair
TRAINING_CODE_SHA256 = "0562bbdfd025de89eb53a381e92044b772db06cc42b59065898b7b048a7346be"

STAGES = ("block", "score", "cluster")
PAIR_COLUMNS = ["record_id_l", "record_id_r", "match_probability"]
MANIFEST_OUTPUTS = (
    "pairs.csv",
    "membership.csv",
    "metrics.json",
    "block.json",
    "score.json",
)


# ---------------------------------------------------------------- Step 1: attribute types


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


# ---------------------------------------------------------------- Step 2: sources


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
        log.info("  %s: %d records, attributes %s", path.stem, len(df), [c for c in df.columns if c in kinds])
    if len(raw) < 2:
        raise ValueError(f"need at least two sources in {normalized_dir}, found {sorted(raw)}")
    return raw, prepared


def source_pairs(sources):
    """Every pair of sources once, in alphabetical order: (dbpedia, forbes), (dbpedia, fullcontact), ..."""
    return list(itertools.combinations(sorted(sources), 2))


# ---------------------------------------------------------------- Step 3: candidate pairs


def candidate_pairs(left, right, col=BLOCK_COL):
    """Every (left, right) pair of records whose `col` shares a word. [from MaDI P1] PyDI's TokenBlocker."""
    lw = left[["unique_id", f"{col}_words"]].explode(f"{col}_words").dropna()
    rw = right[["unique_id", f"{col}_words"]].explode(f"{col}_words").dropna()
    pairs = lw.merge(rw, on=f"{col}_words", suffixes=("_l", "_r"))[["unique_id_l", "unique_id_r"]]
    pairs = pairs.drop_duplicates().sort_values(["unique_id_l", "unique_id_r"], ignore_index=True)
    return pairs.rename(columns={"unique_id_l": "record_id_l", "unique_id_r": "record_id_r"})


# ---------------------------------------------------------------- Step 4: Splink settings, training, scoring


def comparison(col, kind, mismatch_rate=None):
    """Splink comparison levels for one column, chosen by its schema type (most to least similar).

    mismatch_rate (categories only): how often true matches disagree on this column. When given, it is fixed
    instead of learned by EM (see same_name_mismatch_rate)."""
    # [from MaDI P1] names compared by word overlap and spelling similarity; P1 summed them with fixed
    # weights, Splink learns them. The thresholds (0.6, 0.88, 1/5/10%, 2 years) are ours
    # Shared words / all distinct words
    word_jaccard = (
        f'len(list_intersect("{col}_words_l", "{col}_words_r")) / '
        f'len(list_distinct(list_concat("{col}_words_l", "{col}_words_r")))'
    )
    other = cll.ElseLevel()
    # Splink uses the first level that's true for a pair and learns a weight for each
    levels = {
        # exact, most words shared, close spelling, any shared word
        "text": [
            cll.ExactMatchLevel(col),
            cll.CustomLevel(f"{word_jaccard} >= 0.6", label_for_charts="word Jaccard >= 0.6"),
            cll.JaroWinklerLevel(col, 0.88),
            cll.CustomLevel(f"{word_jaccard} > 0", label_for_charts="any shared word"),
        ],
        # same value
        "category": [cll.ExactMatchLevel(col)],
        # same year; within 2 years
        "date": [cll.ExactMatchLevel(col), cll.AbsoluteDifferenceLevel(col, 2)],
        # within 1%, 5%, 10%
        "number": [cll.PercentageDifferenceLevel(col, p) for p in (0.01, 0.05, 0.10)],
        # at least one item in common
        "list": [cll.ArrayIntersectLevel(col, 1)],
    }[kind]
    if kind == "category" and mismatch_rate is not None:
        levels = [cll.ExactMatchLevel(col).configure(m_probability=1 - mismatch_rate, fix_m_probability=True)]
        other = other.configure(m_probability=mismatch_rate, fix_m_probability=True)
    # Plus "missing" first (no evidence) and "else" last (evidence against)
    return CustomComparison(output_column_name=col, comparison_levels=[cll.NullLevel(col), *levels, other])


def coverage(df, col):
    """Share of records with a value in this column (0 to 1)."""
    return df[col].notna().mean()


def same_name_mismatch_rate(left, right, col, block=BLOCK_COL):
    """How often cross-source records with identical names disagree on a category column, or None if too few.

    Splink's EM learns a category's weights from pairs with identical names. When the category is the only other
    column (Forbes-FullContact: name and country), EM can only split those pairs by the category itself, so it
    concludes that true matches never disagree on it, and one mismatch outweighs an identical name. Counting the
    disagreement directly avoids that, with the same assumption Splink already makes for the prior: records
    with identical names are mostly the same entity. No labels are used."""
    both = left[[block, col]].dropna().merge(right[[block, col]].dropna(), on=block, suffixes=("_l", "_r"))
    if len(both) < MIN_SAME_NAME_PAIRS:
        return None
    rate = float((both[f"{col}_l"] != both[f"{col}_r"]).mean())
    # Keep both levels possible, so neither agreement nor disagreement becomes proof on its own
    return min(max(rate, 0.01), 0.99)


def shared_columns(left, right, kinds):
    """Columns both sources have and fill in, in schema order."""
    return [
        c
        for c in kinds
        if c in left.columns and c in right.columns and coverage(left, c) > 0 and coverage(right, c) > 0
    ]


def build_pair_settings(left, right, kinds):
    """Comparisons and blocking for one pair of sources, chosen from the columns both of them have."""
    shared = shared_columns(left, right, kinds)
    # [from MaDI P1] block on the name column, which every source must have
    if BLOCK_COL not in shared:
        raise ValueError(f"both sources need a filled-in {BLOCK_COL!r} column to block on")

    # Category weights measured from identical-name pairs, not learned (see same_name_mismatch_rate)
    rates = {c: same_name_mismatch_rate(left, right, c) for c in shared if kinds[c] == "category"}
    comparisons = [comparison(c, kinds[c], rates.get(c)) for c in shared]
    # A second column to block on during training, so EM can also learn the block column's weights
    categories = [c for c in shared if kinds[c] == "category"]
    train_col = (
        max(categories, key=lambda c: min(coverage(left, c), coverage(right, c))) if categories else None
    )
    return {
        "shared": shared,
        "block_col": BLOCK_COL,
        "train_col": train_col,
        "comparisons": comparisons,
        "category_mismatch_rates": rates,
    }


def quiet_splink():
    """Splink logs every training step at INFO; keep only its warnings."""
    for name in list(logging.root.manager.loggerDict):
        if name.startswith("splink"):
            logging.getLogger(name).setLevel(logging.WARNING)


class TrainingRefused(Exception):
    """Splink would not train a pair's model: a training block with no pairs, or estimates it rejects."""


def add_candidate_ids(left, right, candidates):
    """Each record lists the candidate pairs it is in, so Splink compares exactly step 3's pairs."""
    ids = pd.Series(range(len(candidates)))
    for df, side in ((left, "record_id_l"), (right, "record_id_r")):
        lists = df["unique_id"].map(ids.groupby(candidates[side].values).agg(list))
        df["candidate_ids"] = [v if isinstance(v, list) else [] for v in lists]


def scored_pairs(linker, a, cutoff):
    """The candidates the linker scores at or above the cutoff, with the left record from source a."""
    # Splink can't take a threshold of 1, which it turns into an infinite match weight; filter that case here
    scored = linker.inference.predict(threshold_match_probability=min(cutoff, 0.999)).as_pandas_dataframe()
    scored = scored[scored["match_probability"] >= cutoff]
    # Keep the left record from source a, whichever way round Splink returned it
    flip = scored["source_l"] != a
    return pd.DataFrame(
        {
            "record_id_l": scored["unique_id_l"].where(~flip, scored["unique_id_r"]),
            "record_id_r": scored["unique_id_r"].where(~flip, scored["unique_id_l"]),
            "match_probability": scored["match_probability"].astype(float).round(6),
        }
    )


def train_and_score(a, b, left, right, kinds, candidates, cutoff):
    """Fit one Splink model for the pair (a, b) without labels and score its candidate pairs (step 3's list).

    Raises TrainingRefused when Splink's own training calls refuse (too small to train); any other error stops."""
    settings = build_pair_settings(left, right, kinds)
    block = settings["block_col"]
    log.info(
        "Step 4: %s-%s compares %s; category mismatch rates %s",
        a,
        b,
        settings["shared"],
        settings["category_mismatch_rates"],
    )
    # First three letters, a tighter key for unsupervised training (see below)
    for df in (left, right):
        df[f"{block}_prefix"] = df[block].str[:3]
    add_candidate_ids(left, right, candidates)
    # Splink stacks the two tables, so both keep exactly the same columns: the ones this pair compares
    keep = ["unique_id", "source", *settings["shared"], f"{block}_prefix", "candidate_ids"]
    keep += [f"{c}_words" for c in settings["shared"] if kinds[c] == "text"]
    left, right = left[keep], right[keep]

    linker = Linker(
        [left, right],
        SettingsCreator(
            # Only compare across the two sources
            link_type="link_only",
            unique_id_column_name="unique_id",
            source_dataset_column_name="source",
            comparisons=settings["comparisons"],
            # Two records are compared if they share a candidate pair id, i.e. exactly the pairs from blocking
            blocking_rules_to_generate_predictions=[
                block_on("candidate_ids", arrays_to_explode=["candidate_ids"])
            ],
            retain_intermediate_calculation_columns=False,
        ),
        # One Splink model per pair, run on DuckDB (in-memory, no setup)
        db_api=DuckDBAPI(),
        input_table_aliases=[a, b],
    )

    # How many pairs each training pass below will see, to judge afterwards whether the model is worth using
    rules = [block_on(block)] + (
        [block_on(settings["train_col"], f"{block}_prefix")] if settings["train_col"] else []
    )
    counts = [
        count_comparisons_from_blocking_rule(
            table_or_tables=[left, right],
            blocking_rule=rule,
            link_type="link_only",
            db_api=DuckDBAPI(),
            unique_id_column_name="unique_id",
            source_dataset_column_name="source",
        )["number_of_comparisons_to_be_scored_post_filter_conditions"]
        for rule in rules
    ]
    training_pairs = [int(n) for n in counts] + ([] if settings["train_col"] else [None])

    # Only Splink's own training calls are guarded: their refusal (SplinkException, or a ValueError from its
    # estimates) means "too small to train"; any other error, here or elsewhere, stops the run
    try:
        # How likely two random records are the same entity, from pairs with an identical identifier
        linker.training.estimate_probability_two_random_records_match([block_on(block)], recall=0.7)
        # How often non-matches agree by chance (u values), from random pairs
        linker.training.estimate_u_using_random_sampling(max_pairs=U_SAMPLE_PAIRS, seed=SEED)
        # How often true matches agree (m values), by EM. It runs twice: blocked on identical identifiers
        # (learns the other columns), then on the same category plus the identifier's first letters (learns
        # the identifier). Category m values measured in build_pair_settings stay fixed
        linker.training.estimate_parameters_using_expectation_maximisation(block_on(block))
        if settings["train_col"]:
            linker.training.estimate_parameters_using_expectation_maximisation(
                block_on(settings["train_col"], f"{block}_prefix")
            )
    except (SplinkException, ValueError) as e:
        raise TrainingRefused(
            f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}".rstrip(": ")
        ) from e

    # Score the candidates and keep those at or above the cutoff
    pairs = scored_pairs(linker, a, cutoff)
    log.info("  %d of %d candidates scored >= %s", len(pairs), len(candidates), cutoff)
    model = linker.misc.save_model_to_json()
    info = {
        "compared_columns": settings["shared"],
        "blocking_column": block,
        "category_mismatch_rates": settings["category_mismatch_rates"],
        "pairs_at_or_above_cutoff": len(pairs),
        "training_pairs": training_pairs,
        "untrained_levels": untrained_levels(model),
        "prior": model["probability_two_random_records_match"],
    }
    return pairs, linker, info


class SavedModel:
    """A trained model that came back from a worker process as its JSON, in place of the Linker that trained it:
    run_score only saves a trained pair's model (models/, the store) or lends it to a borrowing pair."""

    def __init__(self, model: dict[str, Any]):
        self.model = model
        self.misc = self

    def save_model_to_json(self, out_path: str | None = None, overwrite: bool = False) -> dict[str, Any]:
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(model_json(self.model))
        return copy.deepcopy(self.model)


def setup_logging(out_dir: Path, mode: str) -> None:
    """Log to the screen and out_dir/run.log: this script's INFO lines, PyDI's and Splink's warnings."""
    path = Path(out_dir) / "run.log"
    if mode == "w":
        path.write_text("")
    # Always appending: worker processes (--workers) add their lines to the same file, and a handler that opened it
    # for writing would write over them
    log_file = logging.FileHandler(path, mode="a")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[log_file, logging.StreamHandler()],
        force=True,
    )
    logging.getLogger().setLevel(logging.WARNING)
    log.setLevel(logging.INFO)
    quiet_splink()


# One pair to train in a worker process: a, b, their prepared records, the attribute kinds, the pair's candidates,
# the cutoff and the output folder (for run.log)
TrainJob = tuple[str, str, pd.DataFrame, pd.DataFrame, dict[str, str], pd.DataFrame, float, Path]
# What the worker sends back: the pairs at or above the cutoff, the model JSON, the training info and, when Splink
# refused to train, the reason (the other three are then None)
TrainResult = tuple[pd.DataFrame | None, dict[str, Any] | None, dict[str, Any] | None, str | None]
# The peak memory of training one large pair (dbpedia with forbes or fullcontact, about 20M comparisons)
WORKER_MEMORY = 8 * 1024**3


def _train_in_worker(job: TrainJob) -> TrainResult:
    """One pair's train_and_score in a worker process: (pairs, model JSON, info, None), or (None, None, None, the
    reason) when Splink refuses to train. Any other error is raised in the parent by future.result()."""
    a, b, left, right, kinds, candidates, cutoff, out_dir = job
    setup_logging(out_dir, "a")
    try:
        pairs, linker, info = train_and_score(a, b, left, right, kinds, candidates, cutoff)
    except TrainingRefused as e:
        return None, None, None, str(e)
    return pairs, linker.misc.save_model_to_json(), info, None


def train_in_parallel(jobs: list[TrainJob], workers: int) -> dict[str, TrainResult]:
    """Train several pairs at once, one process each (each runs its own DuckDB, which uses every core it sees, so the
    small pairs finishing early leave their cores to the large ones). Returns {pair: _train_in_worker's result}.

    Training a pair reads nothing another pair writes, and a pair's model does not depend on how many threads
    DuckDB had, so the results are the ones one at a time would give. "spawn" starts clean processes on Linux and macOS
    alike, without copying the parent's DuckDB or thread state."""
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        futures = {f"{job[0]}__{job[1]}": pool.submit(_train_in_worker, job) for job in jobs}
        return {name: future.result() for name, future in futures.items()}


# Where a container's memory limit is: cgroup v2, then v1
CGROUP_MEMORY_FILES = ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")


def memory_limit(paths: tuple[str | Path, ...] = CGROUP_MEMORY_FILES) -> int | None:
    """Bytes of memory this process may use: the container's limit (cgroup v2 or v1) when it has one, else the
    machine's; None when neither can be read."""
    for path in paths:
        try:
            text = Path(path).read_text().strip()
        except OSError:
            continue
        # "max" (v2) or a huge number (v1) means no limit: fall through to the machine's memory
        if text.isdigit() and int(text) < 2**60:
            return int(text)
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def resolve_workers(requested: int, pairs_to_train: int) -> int:
    """How many pairs to train at once: --workers N as given; --workers 0 one per pair to train, at most one per
    CPU and one per WORKER_MEMORY of memory (a large pair peaks at about 8 GiB)."""
    if requested > 0:
        wanted = requested
    else:
        wanted = os.cpu_count() or 1
        memory = memory_limit()
        if memory is not None:
            wanted = min(wanted, memory // WORKER_MEMORY)
    return max(1, min(wanted, pairs_to_train))


def untrained_levels(model):
    """Comparison levels training never estimated: non-null levels without an m or u value in the saved model."""
    return sum(
        1
        for comparison in model["comparisons"]
        for level in comparison["comparison_levels"]
        if not level.get("is_null_level") and ("m_probability" not in level or "u_probability" not in level)
    )


def training_verdict(training_pairs, untrained, error, min_pairs):
    """None when a pair's model counts as trained, else the reason it does not. min_pairs 0: both checks off."""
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


def score_with_model(a, b, left, right, kinds, candidates, cutoff, model):
    """Score the pair (a, b)'s candidates with another pair's trained model, used as it is (nothing re-estimated).

    The donor's settings already compare records that share a candidate pair id, so this pair's own candidate file
    rows are what gets scored."""
    compared = [c["output_column_name"] for c in model["comparisons"]]
    add_candidate_ids(left, right, candidates)
    keep = [
        "unique_id",
        "source",
        *compared,
        *(f"{c}_words" for c in compared if kinds[c] == "text"),
        "candidate_ids",
    ]
    tables = []
    for df in (left, right):
        df = df.copy()
        for col in keep:
            if col not in df.columns:
                df[col] = (
                    None  # a column the source lacks lands on the comparison's "missing" level: no evidence
                )
        tables.append(df[keep])
    linker = Linker(tables, model, db_api=DuckDBAPI(), input_table_aliases=[a, b])
    return scored_pairs(linker, a, cutoff), linker


def keep_one_record_per_source(
    raw: dict[str, pd.DataFrame],
    trained_links: pd.DataFrame,
    borrowed_links: pd.DataFrame | None = None,
    jev_links: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Keep the links that join records into clusters with at most one record per source, strongest first.

    Weak links chained different companies into one cluster: a 0.01 link between DBpedia and FullContact joined
    two Forbes companies. Every record starts as its own cluster. A link inside one cluster is kept. A link between
    two clusters that share a source is dropped; otherwise the clusters merge and the link is kept. Trained links
    go first, then borrowed ones, then Jev's (merge), each strongest first with ties broken by record IDs, so the
    result does not depend on the row order.

    trained_links, borrowed_links, jev_links: id1, id2, score, pair (the pair of sources, such as dbpedia__forbes).
    Returns the links kept, in the order they were processed, and the number dropped per pair."""
    parent = {rid: rid for df in raw.values() for rid in df["record_id"]}
    sources = {rid: {name} for name, df in raw.items() for rid in df["record_id"]}

    def root(rid: str) -> str:
        while parent[rid] != rid:
            parent[rid] = parent[parent[rid]]  # path halving
            rid = parent[rid]
        return rid

    kept, dropped = [], Counter()
    for links in (trained_links, borrowed_links, jev_links):
        if links is None:
            continue
        ordered = links.sort_values(["score", "id1", "id2"], ascending=[False, True, True])
        for link in ordered.itertuples(index=False):
            x, y = root(link.id1), root(link.id2)
            if x != y:
                if sources[x] & sources[y]:
                    dropped[link.pair] += 1
                    continue
                parent[y] = x
                sources[x] |= sources.pop(y)
            kept.append(link)
    return pd.DataFrame(kept, columns=trained_links.columns), dict(dropped)


# ---------------------------------------------------------------- Step 4: saved models


def model_json(model: dict[str, Any]) -> str:
    """A model as Splink's own save_model_to_json writes it (indent 4, keys in order), so models/<pair>.json is the
    same file whether the pair trained in this process or in a worker, and the store's model.json matches it."""
    return json.dumps(model, indent=4)


def training_code_sha256() -> str:
    """The sha256 of the source of the functions a trained model depends on: preparing the records, the comparisons
    and their settings, and the training calls (checked against TRAINING_CODE_SHA256 by the tests)."""
    functions = (
        load_attribute_kinds,
        words,
        parse_list,
        prepare,
        comparison,
        coverage,
        same_name_mismatch_rate,
        shared_columns,
        build_pair_settings,
        train_and_score,
        untrained_levels,
    )
    return hashlib.sha256("\n".join(inspect.getsource(f) for f in functions).encode()).hexdigest()


def model_key(args: argparse.Namespace, a: str, b: str) -> tuple[str, dict[str, Any]]:
    """The saved-model key of the pair (a, b), and what it is made of: the sha256 of both sources' files, the
    schema, every setting training reads, the Splink and DuckDB versions and MODEL_FORMAT. The cutoff and
    --min-training-pairs are not in it: they decide what is done with a model, not what it is."""
    inputs = {
        "model_format": MODEL_FORMAT,
        "pair": f"{a}__{b}",
        "sources": {s: sha256(Path(args.normalized_dir) / f"{s}.csv") for s in (a, b)},
        "schema": sha256(args.schema),
        "settings": {
            "block_col": BLOCK_COL,
            "min_same_name_pairs": MIN_SAME_NAME_PAIRS,
            "u_sample_pairs": U_SAMPLE_PAIRS,
            "seed": SEED,
        },
        "versions": {p: version(p) for p in ("splink", "duckdb")},
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(), inputs


def load_saved_model(store: Path, name: str, key: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(model, meta) saved for this pair and key, or None. meta.json is written last, so a model without it (a save
    that stopped halfway) is not used."""
    folder = store / name / key
    if not (folder / "meta.json").is_file() or not (folder / "model.json").is_file():
        return None
    try:
        meta = json.loads((folder / "meta.json").read_text())
        model_bytes = (folder / "model.json").read_bytes()
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        log.warning("Step 4: %s: cannot read the saved model %s (%s), training again", name, folder, e)
        return None
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get("info"), dict)
        or not ({"training_pairs", "untrained_levels", "prior"} <= meta["info"].keys())
    ):
        log.warning("Step 4: %s: saved model %s has an incomplete meta.json, training again", name, folder)
        return None
    if meta.get("model_sha256") != hashlib.sha256(model_bytes).hexdigest():
        log.warning("Step 4: %s: saved model %s does not match its meta.json, training again", name, folder)
        return None
    return json.loads(model_bytes), meta


def save_model(
    store: Path, name: str, key: str, key_inputs: dict[str, Any], model: dict[str, Any], info: dict[str, Any]
) -> tuple[Path, dict[str, Any]]:
    """Write model.json, then meta.json (which marks the save complete), in store/<pair>/<key>/."""
    folder = store / name / key
    folder.mkdir(parents=True, exist_ok=True)
    model_bytes = model_json(model).encode()
    (folder / "model.json").write_bytes(model_bytes)
    meta = {
        "pair": name,
        "key": key,
        "key_inputs": key_inputs,
        "model_sha256": hashlib.sha256(model_bytes).hexdigest(),
        "info": {k: v for k, v in info.items() if k != "pairs_at_or_above_cutoff"},
        "git_sha": os.environ.get("GIT_SHA", ""),
    }
    write_json(folder / "meta.json", meta)
    return folder, meta


def has_names(df):
    """Whether any record of a source has a name to block on."""
    return BLOCK_COL in df.columns and bool(df[BLOCK_COL].notna().any())


# ---------------------------------------------------------------- Step 5: one-to-one links


def link_cutoff(args: argparse.Namespace, mode: str) -> float:
    """The cutoff a pair's links need: --cutoff, or for a borrowed pair at least --borrowed-cutoff."""
    return max(args.borrowed_cutoff, args.cutoff) if mode == "borrowed" else args.cutoff


def one_to_one(pairs: pd.DataFrame, cutoff: float) -> pd.DataFrame:
    """Greedy one-to-one cleanup on the pairs at or above the cutoff. [from MaDI P1] PyDI's
    GreedyOneToOneMatchingAlgorithm, with ties broken by record ID.

    pairs: id1, id2, score. Strongest first; each record keeps only its best link to the other source. PyDI sorts by
    score alone with an unstable sort, so among tied scores (16,236 records on the benchmark have two partners at
    one score) the links it kept depended on how the machine's sort ordered them: a Mac and the cloud could
    cluster the same pairs differently. Here the order is score, then record IDs, on every machine."""
    kept = pairs[pairs["score"] >= cutoff].sort_values(["score", "id1", "id2"], ascending=[False, True, True])
    linked, chosen = set(), []
    for position, (id1, id2) in enumerate(zip(kept["id1"], kept["id2"], strict=False)):
        if id1 not in linked and id2 not in linked:
            chosen.append(position)
            linked.update((id1, id2))
    return kept.iloc[chosen].reset_index(drop=True)


# ---------------------------------------------------------------- Step 6: clusters


def build_clusters(raw, kept_pairs):
    """Join the kept links into clusters: records connected by any chain of links share a cluster.

    kept_pairs: the links keep_one_record_per_source left, so no chain joins two records of one source; only
    id1 and id2 are read. [from MaDI P1] connected components, as PyDI's build_record_groups_from_correspondences
    does."""
    members = pd.concat([df[["record_id", "source"]] for df in raw.values()], ignore_index=True)
    graph = nx.Graph()
    # Every record is a node, so unlinked records become clusters of one
    graph.add_nodes_from(members["record_id"])
    graph.add_edges_from(zip(kept_pairs["id1"], kept_pairs["id2"], strict=False))
    # Cluster IDs numbered by each cluster's smallest record_id, so reruns give the same IDs
    clusters = sorted(sorted(c) for c in nx.connected_components(graph))
    cluster_of = {rid: f"c{i:05d}" for i, c in enumerate(clusters) for rid in c}
    members["cluster_id"] = members["record_id"].map(cluster_of)
    log.info(
        "Step 6: %d records in %d clusters (%d multi-record)",
        len(members),
        len(clusters),
        sum(len(c) > 1 for c in clusters),
    )
    return members.sort_values(["cluster_id", "source", "record_id"])[["record_id", "source", "cluster_id"]]


# ---------------------------------------------------------------- Label checks (read-only)


def load_labels(labels_dir: str | Path | None) -> dict[frozenset[str], bool]:
    """MaDI's labelled validation pairs as {frozenset(id1, id2): is_match}, or {} if there are none."""
    files = sorted(Path(labels_dir).glob(LABEL_FILES)) if labels_dir and Path(labels_dir).is_dir() else []
    labels = {}
    for path in files:
        df = pd.read_csv(path, header=None, names=["id1", "id2", "label"], dtype=str)
        for a, b, label in df.itertuples(index=False):
            labels[frozenset((a, b))] = str(label).strip().lower() in ("true", "1")
    return labels


def label_check(
    stage: str, labels: dict[frozenset[str], bool], kept: set[frozenset[str]]
) -> dict[str, int | float] | None:
    """Log and return how many labelled true pairs `kept` (a set of frozensets) still holds after a stage."""
    if not labels:
        return None
    true = [p for p, is_match in labels.items() if is_match]
    hits = sum(p in kept for p in true)
    false_hits = sum(p in kept for p, is_match in labels.items() if not is_match)
    log.info(
        "  check (validation labels, not used to match): %s keeps %d of %d true pairs (%.3f); "
        "%d labelled non-matches",
        stage,
        hits,
        len(true),
        hits / len(true),
        false_hits,
    )
    return {
        "true_pairs_kept": hits,
        "true_pairs": len(true),
        "share": round(hits / len(true), 4),
        "labelled_non_matches_kept": false_hits,
    }


def cluster_check(
    labels: dict[frozenset[str], bool], membership: pd.DataFrame
) -> dict[str, int | float] | None:
    """Label check on the clusters: how many labelled true pairs share a cluster, as fusion sees them."""
    cluster = membership.set_index("record_id")["cluster_id"].to_dict()
    together = {
        p
        for p in labels
        if len(p) == 2 and None not in (ids := [cluster.get(r) for r in p]) and ids[0] == ids[1]
    }
    return label_check("cluster (same cluster)", labels, together)


def pair_set(df):
    """The pairs of a pairs/candidates table as unordered {id, id} sets, to compare with the labels."""
    return set(map(frozenset, zip(df["record_id_l"], df["record_id_r"], strict=False)))


# ---------------------------------------------------------------- Files


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path: str | Path, obj: object) -> None:
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def read_json(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found: run the earlier stage first (python cli.py all runs them all)"
        )
    return json.loads(path.read_text())


def read_pairs(path: str | Path, columns: list[str]) -> pd.DataFrame:
    if not Path(path).is_file():
        raise FileNotFoundError(
            f"{path} not found: run the earlier stage first (python cli.py all runs them all)"
        )
    return pd.read_csv(path, dtype={c: str for c in columns if c.startswith("record_id")})[columns]


def candidate_path(out_dir: Path, blocked: dict[str, Any] | None) -> Path:
    """Older block reports describe a CSV. A standalone Jev chunk can omit the report."""
    parquet = out_dir / "candidates.parquet"
    if blocked is None:
        return parquet if parquet.is_file() else out_dir / "candidates.csv"
    fmt = blocked.get("candidate_format", "csv")
    if fmt not in ("csv", "parquet"):
        raise ValueError(f"Unknown candidate format in {out_dir / 'block.json'}: {fmt!r}")
    return out_dir / f"candidates.{fmt}"


def write_candidates(out_dir: Path, candidates: pd.DataFrame) -> None:
    """Publish a complete Parquet file with two string columns, even for an empty block."""
    with TemporaryDirectory(dir=out_dir) as tmp:
        path = Path(tmp) / "candidates.parquet"
        with duckdb.connect(config={"threads": "1"}) as con:
            con.register("candidate_rows", candidates)
            con.execute(
                "COPY (SELECT record_id_l::VARCHAR AS record_id_l, record_id_r::VARCHAR AS record_id_r "
                "FROM candidate_rows) TO ? (FORMAT PARQUET, COMPRESSION SNAPPY)",
                [str(path)],
            )
        path.replace(out_dir / path.name)


def read_candidates(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found: run the earlier stage first (python cli.py block)")
    if path.suffix == ".csv":
        return pd.read_csv(path, dtype=str, keep_default_na=False)[["record_id_l", "record_id_r"]]
    with duckdb.connect(config={"threads": "1"}) as con:
        return con.execute(
            "SELECT record_id_l, record_id_r FROM read_parquet(?, hive_partitioning=false)",
            [glob.escape(str(path))],
        ).fetchdf()


def input_hashes(args: argparse.Namespace, raw: dict[str, pd.DataFrame]) -> dict[str, str]:
    """sha256 of the schema and of each source's normalized file, by file name (the folders differ in and out of
    the container). block.json and score.json record them, so a later stage can tell the inputs changed."""
    files = {"target_schema.json": Path(args.schema)}
    files.update({f"{s}.csv": Path(args.normalized_dir) / f"{s}.csv" for s in sorted(raw)})
    return {name: sha256(path) for name, path in files.items()}


def check_inputs(report: dict[str, Any], current: dict[str, str], earlier: str) -> None:
    """Stop if the sources or schema changed since the earlier stage wrote `report`: its files would describe other
    records. A report without hashes (written before they were recorded) is trusted."""
    recorded = report.get("inputs")
    if recorded is not None and recorded != current:
        changed = sorted(k for k in set(recorded) | set(current) if recorded.get(k) != current.get(k))
        raise ValueError(
            f"{', '.join(changed)} changed since `{earlier}` ran: rerun `python cli.py {earlier}` "
            f"and the stages after it (or `python cli.py all`)"
        )


# ---------------------------------------------------------------- Stages


def run_block(
    args: argparse.Namespace,
    kinds: dict[str, str],
    raw: dict[str, pd.DataFrame],
    prepared: dict[str, pd.DataFrame],
    labels: dict[frozenset[str], bool],
) -> None:
    """Steps 1-3: write candidates.parquet (every cross-source pair that shares a name word) and block.json."""
    log.info("Step 3: list candidate pairs (names share a word)")
    out, report = [pd.DataFrame(columns=["record_id_l", "record_id_r"])], {}
    for a, b in source_pairs(raw):
        if not (has_names(prepared[a]) and has_names(prepared[b])):
            # A source with no names (an empty upload, say) has nothing to block on; score skips the pair
            report[f"{a}__{b}"] = {"candidate_pairs": 0}
            log.warning(
                "  %s-%s: no candidate pairs, %s has no record with a name",
                a,
                b,
                a if not has_names(prepared[a]) else b,
            )
            continue
        pairs = candidate_pairs(prepared[a], prepared[b])
        report[f"{a}__{b}"] = {"candidate_pairs": len(pairs)}
        log.info("  %s-%s: %d candidate pairs", a, b, len(pairs))
        out.append(pairs)
    candidates = pd.concat(out, ignore_index=True)
    write_candidates(args.out_dir, candidates)
    write_json(
        args.out_dir / "block.json",
        {
            "inputs": input_hashes(args, raw),
            "candidate_format": "parquet",
            "pairs": report,
            "check": label_check("block", labels, pair_set(candidates)),
        },
    )
    (args.out_dir / "candidates.csv").unlink(missing_ok=True)


def run_score(
    args: argparse.Namespace,
    kinds: dict[str, str],
    raw: dict[str, pd.DataFrame],
    prepared: dict[str, pd.DataFrame],
    labels: dict[frozenset[str], bool],
) -> None:
    """Step 4: train one Splink model per pair of sources, score its candidates, write pairs.csv and models/.

    A pair that can't be trained borrows a trained pair's model (see the module docstring)."""
    inputs = input_hashes(args, raw)
    blocked = read_json(args.out_dir / "block.json")
    check_inputs(blocked, inputs, "block")
    candidates = read_candidates(candidate_path(args.out_dir, blocked))
    (args.out_dir / "models").mkdir(exist_ok=True)
    source = pd.concat([df[["record_id", "source"]] for df in raw.values()]).set_index("record_id")["source"]

    def candidates_of(a, b):
        mine = candidates[
            (candidates["record_id_l"].map(source) == a) & (candidates["record_id_r"].map(source) == b)
        ]
        return mine.reset_index(drop=True)

    store = Path(args.model_store) if args.model_store else None
    # Which pairs have a saved model, and which have to train
    plans = {}
    for a, b in source_pairs(raw):
        if has_names(prepared[a]) and has_names(prepared[b]):
            key, key_inputs = model_key(args, a, b) if store else (None, None)
            found = load_saved_model(store, f"{a}__{b}", key) if store and not args.retrain else None
            plans[f"{a}__{b}"] = (key, key_inputs, found)
    to_train = [(a, b) for a, b in source_pairs(raw) if f"{a}__{b}" in plans and not plans[f"{a}__{b}"][2]]
    workers = resolve_workers(args.workers, len(to_train))
    trained_elsewhere = {}
    if workers > 1:
        log.info(
            "Step 4: training %d pairs in %d processes: %s",
            len(to_train),
            workers,
            ", ".join(f"{a}__{b}" for a, b in to_train),
        )
        trained_elsewhere = train_in_parallel(
            [
                (
                    a,
                    b,
                    prepared[a].copy(),
                    prepared[b].copy(),
                    kinds,
                    candidates_of(a, b),
                    args.cutoff,
                    args.out_dir,
                )
                for a, b in to_train
            ],
            workers,
        )

    out, report, linkers, untrained, saved, new_models = [], {}, {}, [], {}, []
    for a, b in source_pairs(raw):
        name = f"{a}__{b}"
        if name not in plans:
            side = a if not has_names(prepared[a]) else b
            report[name] = {
                "mode": "skipped",
                "reason": f"{side} has no record with a name",
                "training_pairs": None,
                "untrained_levels": None,
                "prior": None,
            }
            log.warning("Step 4: %s skipped: %s", name, report[name]["reason"])
            continue
        key, key_inputs, found = plans[name]
        if found:
            # A model trained earlier on these same inputs: score with it, as `train_and_score` would have
            model, meta = found
            mine = candidates_of(a, b)
            pairs, linker = score_with_model(
                a, b, prepared[a].copy(), prepared[b].copy(), kinds, mine, args.cutoff, model
            )
            info = {**meta["info"], "pairs_at_or_above_cutoff": len(pairs)}
            log.info(
                "Step 4: %s: loaded the saved model %s: %d of %d candidates scored >= %s",
                name,
                key[:12],
                len(pairs),
                len(mine),
                args.cutoff,
            )
            error = None
        elif name in trained_elsewhere:
            pairs, model, info, error = trained_elsewhere[name]
            linker = SavedModel(model) if model is not None else None
            if error:
                log.warning("Step 4: %s: Splink could not train: %s", name, error)
                info = {"training_pairs": None, "untrained_levels": None, "prior": None}
        else:
            try:
                pairs, linker, info = train_and_score(
                    a, b, prepared[a].copy(), prepared[b].copy(), kinds, candidates_of(a, b), args.cutoff
                )
                error = None
            except TrainingRefused as e:
                log.warning("Step 4: %s: Splink could not train", name, exc_info=True)
                pairs, linker, info = (
                    None,
                    None,
                    {"training_pairs": None, "untrained_levels": None, "prior": None},
                )
                error = str(e)
        reason = training_verdict(
            info["training_pairs"], info["untrained_levels"], error, args.min_training_pairs
        )
        report[name] = {**info, "mode": "trained" if reason is None else "untrained", "reason": reason}
        if store:
            saved[name] = {"key": key, "loaded": bool(found)}
        if reason is None:
            linkers[name] = linker
            out.append(pairs)
            if store and not found:
                try:
                    folder, meta = save_model(
                        store, name, key, key_inputs, linker.misc.save_model_to_json(), info
                    )
                except OSError as e:
                    # A store this run can only read (a local rerun of a cloud pipeline, or a step whose service
                    # account cannot write the bucket): matching goes on, the pair just trains again next time.
                    # score.json says so too, so a store that never fills is visible without reading the log
                    saved[name]["save_error"] = f"{type(e).__name__}: {e}"
                    log.warning(
                        "Step 4: %s: NOT SAVED: could not write its model to the model store %s (%s). "
                        "Matching goes on, but this pair will train again on every run until the store "
                        "is writable",
                        name,
                        store,
                        e,
                    )
                else:
                    new_models.append({"pair": name, "key": key, "dir": str(folder), "meta": meta})
                    log.info("Step 4: %s: saved its model as %s", name, folder)
        else:
            log.warning("Step 4: %s not trained: %s", name, reason)
            untrained.append((a, b))
    if not linkers:
        raise ValueError(
            "no pair of sources could be trained: "
            + "; ".join(f"{name}: {m['reason']}" for name, m in report.items())
        )

    # The pairs that could not be trained borrow the model of the trained pair that compares most of their columns
    trained = {name: report[name]["compared_columns"] for name in linkers}
    for a, b in untrained:
        name = f"{a}__{b}"
        donor = choose_donor(shared_columns(prepared[a], prepared[b], kinds), trained)
        model = copy.deepcopy(linkers[donor].misc.save_model_to_json())
        prior = borrowed_prior(len(prepared[a]), len(prepared[b]), args.match_share)
        model["probability_two_random_records_match"] = prior
        mine = candidates_of(a, b)
        pairs, linkers[name] = score_with_model(
            a, b, prepared[a].copy(), prepared[b].copy(), kinds, mine, args.cutoff, model
        )
        # The donor's settings, not those of a model this pair trained and the checks threw away
        report[name].update(
            mode="borrowed",
            borrowed_from=donor,
            prior=prior,
            compared_columns=trained[donor],
            blocking_column=report[donor]["blocking_column"],
            category_mismatch_rates=report[donor]["category_mismatch_rates"],
            pairs_at_or_above_cutoff=len(pairs),
        )
        log.info(
            "Step 4: %s borrows %s's model: %d of %d candidates scored >= %s",
            name,
            donor,
            len(pairs),
            len(mine),
            args.cutoff,
        )
        out.append(pairs)

    # Models of an earlier run go only now, once every pair has a model: models/ then holds only this run's pairs
    # (a removed source leaves none behind), and a run that fails keeps the earlier ones
    for old in (args.out_dir / "models").glob("*.json"):
        old.unlink()
    for name, linker in linkers.items():
        linker.misc.save_model_to_json(str(args.out_dir / "models" / f"{name}.json"), overwrite=True)
    pairs = pd.concat(out, ignore_index=True).sort_values(["record_id_l", "record_id_r"])
    pairs.to_csv(args.out_dir / "pairs.csv", index=False)
    # The score settings go in score.json too, so the manifest records them even when cluster runs on its own.
    # Which saved models were used sits apart from `pairs`, so metrics.json is the same whether a model was loaded
    report_json = {
        "cutoff": args.cutoff,
        "min_training_pairs": args.min_training_pairs,
        "match_share": args.match_share,
        "inputs": inputs,
        "pairs": report,
        "check": label_check("score", labels, pair_set(pairs)),
    }
    if store:
        report_json["model_store"] = {"path": str(store), "pairs": saved}
    write_json(args.out_dir / "score.json", report_json)
    if args.wandb:
        import tracking  # W&B only when asked for

        tracking.log_trained_models(
            new_models,
            {
                "cutoff": args.cutoff,
                "u_sample_pairs": U_SAMPLE_PAIRS,
                "seed": SEED,
                "model_format": MODEL_FORMAT,
                "sources": sorted(raw),
            },
        )


def run_cluster(
    args: argparse.Namespace,
    kinds: dict[str, str],
    raw: dict[str, pd.DataFrame],
    prepared: dict[str, pd.DataFrame],
    labels: dict[frozenset[str], bool],
) -> None:
    """Steps 5-7: one-to-one links at --cutoff, clusters, then membership.csv, metrics.json and manifest.json."""
    scored = read_json(args.out_dir / "score.json")
    check_inputs(scored, input_hashes(args, raw), "score")
    if args.cutoff < scored["cutoff"]:
        raise ValueError(
            f"--cutoff {args.cutoff} is below the {scored['cutoff']} that pairs.csv was scored at: "
            f"rerun `python cli.py score --cutoff {args.cutoff}` first"
        )
    blocked = read_json(args.out_dir / "block.json")
    pairs = read_pairs(args.out_dir / "pairs.csv", ["record_id_l", "record_id_r", "match_probability"])
    source = pd.concat([df[["record_id", "source"]] for df in raw.values()]).set_index("record_id")["source"]

    # Step 5: one-to-one within each pair of sources; a pair with a borrowed model links only at --borrowed-cutoff
    # Trained pairs by name: a score.json from before the fallback has no `mode`, so `mode == "trained"` would miss them
    links, borrowed, metrics, trained_names = [], [], {}, set()
    for a, b in source_pairs(raw):
        name = f"{a}__{b}"
        info = scored["pairs"].get(name, {})
        mode = info.get("mode", "trained")
        if mode == "skipped":
            metrics[name] = {**blocked["pairs"].get(name, {}), **info}
            continue
        # Never looser than --cutoff, which the trained pairs use
        cutoff = link_cutoff(args, mode)
        mine = pairs[(pairs["record_id_l"].map(source) == a) & (pairs["record_id_r"].map(source) == b)]
        clean = one_to_one(mine.set_axis(["id1", "id2", "score"], axis=1), cutoff)
        log.info(
            "Step 5: %s-%s keeps %d links at cutoff %s%s",
            a,
            b,
            len(clean),
            cutoff,
            " (borrowed model)" if mode == "borrowed" else "",
        )
        if mode == "borrowed":
            borrowed.append(clean[["id1", "id2", "score"]].assign(pair=name))
        else:
            links.append(clean[["id1", "id2", "score"]].assign(pair=name))
            trained_names.add(name)
        metrics[name] = {
            **blocked["pairs"].get(name, {}),
            **info,
            "cutoff": cutoff,
            "links_after_one_to_one": len(clean),
        }
    trained = pd.concat(links, ignore_index=True)
    # Step 6: join the links strongest first, trained ones before borrowed ones, and drop a link that would put two
    # records of one source into one cluster
    borrowed_links = pd.concat(borrowed, ignore_index=True) if borrowed else None
    kept, dropped = keep_one_record_per_source(raw, trained, borrowed_links)
    log.info(
        "Step 6: dropped %d links that would put two records of one source in a cluster",
        sum(dropped.values()),
    )
    for name, m in metrics.items():
        if name in trained_names:
            m["links_dropped_same_source"] = dropped.get(name, 0)
        elif m.get("mode") == "borrowed":
            m["borrowed_links_dropped"] = dropped.get(name, 0)
    membership = build_clusters(raw, kept)

    # Label checks: same cluster counts as matched, as fusion sees it
    checks = {
        "block": blocked.get("check"),
        "score": scored.get("check"),
        "cluster": cluster_check(labels, membership),
    }

    # Step 7
    membership.to_csv(args.out_dir / "membership.csv", index=False)
    write_json(args.out_dir / "metrics.json", {**metrics, "validation_checks": checks})
    write_manifest(args, raw, scored)
    log.info("Step 7: wrote membership.csv, metrics.json, manifest.json in %s", args.out_dir)


def write_manifest(
    args: argparse.Namespace,
    raw: dict[str, pd.DataFrame],
    scored: dict[str, Any],
    outputs: tuple[str, ...] | list[str] | None = None,
    extra_inputs: list[Path] | None = None,
    extra_params: dict[str, Any] | None = None,
) -> None:
    """manifest.json: versions, settings and file hashes, to trace a result back.

    scored: score.json, for the settings the score stage used (it may have run with other options).
    outputs, extra_inputs, extra_params: what `merge` adds (its files, the chunks' files, its settings)."""
    inputs = (
        [Path(args.schema)] + [Path(args.normalized_dir) / f"{s}.csv" for s in raw] + (extra_inputs or [])
    )
    if outputs is None:
        candidate = candidate_path(args.out_dir, read_json(args.out_dir / "block.json"))
        outputs = (candidate.name, *MANIFEST_OUTPUTS)
    outputs = [args.out_dir / f for f in outputs]
    write_json(
        args.out_dir / "manifest.json",
        {
            "container": "matching",
            "git_sha": os.environ.get("GIT_SHA", ""),
            "versions": {p: version(p) for p in ("splink", "duckdb", "uma-pydi", "pandas")},
            # Every setting that decides which links are made
            "params": {
                "cutoff": args.cutoff,
                "borrowed_cutoff": args.borrowed_cutoff,
                "score_cutoff": scored["cutoff"],
                "min_training_pairs": scored.get("min_training_pairs"),
                "match_share": scored.get("match_share"),
                "min_same_name_pairs": MIN_SAME_NAME_PAIRS,
                "u_sample_pairs": U_SAMPLE_PAIRS,
                "seed": SEED,
                **(extra_params or {}),
            },
            "inputs": {str(p): sha256(p) for p in inputs},
            "outputs": {str(p): sha256(p) for p in outputs},
        },
    )


# ---------------------------------------------------------------- Merge: the chunks of one upload

LINK_COLUMNS = ["id1", "id2", "score", "pair", "group", "cutoff"]


class MergeError(Exception):
    """A check of `merge` failed: main prints it and exits 2."""


class Chunk(NamedTuple):
    """One chunk's `all` output; its pair rows have a `pair` column (the pair of sources)."""

    folder: Path
    score: dict[str, Any]  # score.json
    records: pd.DataFrame  # normalized/<added>.csv: the upload records of this chunk
    bench: pd.DataFrame  # pairs.csv rows between benchmark records
    upload: pd.DataFrame  # pairs.csv rows with an upload record
    jev: pd.DataFrame | None  # jev_pairs.csv, if the chunk has one


def chunk_file(folder: Path, name: str) -> Path:
    path = folder / name
    if not path.is_file():
        raise MergeError(f"{path} not found: run `python cli.py all` on the chunk first")
    return path


def name_pairs(pairs: pd.DataFrame, source: pd.Series, allowed: set[str], path: Path) -> pd.DataFrame:
    """Add `pair` (dbpedia__forbes) to each row; an unknown record or sources out of order is an error."""
    names = pairs["record_id_l"].map(source) + "__" + pairs["record_id_r"].map(source)
    bad = ~names.isin(allowed)
    if bad.any():
        raise MergeError(
            f"{path}: {bad.sum()} pairs have an unknown record or a pair of sources not in {sorted(allowed)}"
        )
    return pairs.assign(pair=names)


def check_upload_side(rows: pd.DataFrame, source: pd.Series, added: str, ids: set[str], path: Path) -> None:
    """Every pair names only upload records of its own chunk."""
    left = rows["record_id_l"]
    upload_side = left.where(left.map(source) == added, rows["record_id_r"])
    foreign = upload_side[~upload_side.isin(ids)]
    if len(foreign):
        raise MergeError(
            f"{path}: {len(foreign)} pairs name {added} records not in this chunk, such as {foreign.iloc[0]}"
        )


def load_chunk(
    folder: Path,
    args: argparse.Namespace,
    raw: dict[str, pd.DataFrame],
    source: pd.Series,
    current: dict[str, str],
) -> Chunk:
    """Read a chunk's files and check that its benchmark sources are the ones merge was given."""
    added = args.added_source
    score = read_json(chunk_file(folder, "matching/score.json"))
    recorded = score.get("inputs", {})
    changed = sorted(
        k for k in set(recorded) | set(current) if k != f"{added}.csv" and recorded.get(k) != current.get(k)
    )
    if changed:
        raise MergeError(
            f"{folder} was matched on other {', '.join(changed)} than those in {args.normalized_dir}"
        )
    if args.cutoff < score["cutoff"]:
        raise MergeError(
            f"--cutoff {args.cutoff} is below the {score['cutoff']} that {folder} was scored at: "
            f"run `python cli.py all --cutoff {args.cutoff}` on the chunk first"
        )
    upload_path = chunk_file(folder, f"normalized/{added}.csv")
    if recorded.get(f"{added}.csv") != sha256(upload_path):
        raise MergeError(f"{upload_path} is not the {added}.csv that {folder} was matched on")
    upload = pd.read_csv(upload_path, dtype=str, keep_default_na=False)
    ids = set(upload["record_id"])
    everything = {f"{a}__{b}" for a, b in source_pairs(raw)}
    with_upload = {f"{a}__{b}" for a, b in source_pairs(raw) if added in (a, b)}
    path = chunk_file(folder, "matching/pairs.csv")
    pairs = name_pairs(read_pairs(path, PAIR_COLUMNS), source, everything, path)
    is_upload = pairs["pair"].isin(with_upload)
    check_upload_side(pairs[is_upload], source, added, ids, path)
    jev = None
    if (folder / "matching/jev_pairs.csv").is_file():
        path = folder / "matching/jev_pairs.csv"
        jev = name_pairs(read_pairs(path, PAIR_COLUMNS), source, with_upload, path)
        check_upload_side(jev, source, added, ids, path)
    return Chunk(folder, score, upload, pairs[~is_upload], pairs[is_upload], jev)


def check_chunks(chunks: list[Chunk], raw: dict[str, pd.DataFrame], added: str) -> tuple[int, int]:
    """Check the chunks fit together. Returns how many benchmark pairs score differently beyond the tolerance, and
    how many benchmark pairs are in some chunk's file but not in chunk 000's, or the other way round."""
    counts = Counter(i for c in chunks for i in c.records["record_id"])
    overlap = sorted(i for i, n in counts.items() if n > 1)
    if overlap:
        raise MergeError(
            f"{len(overlap)} {added} record IDs appear more than once across the chunks, such as {overlap[0]}"
        )
    upload = set(raw[added]["record_id"])
    if set(counts) != upload:
        raise MergeError(
            f"the chunks hold {len(set(counts) - upload)} records that are not in {added}.csv and miss "
            f"{len(upload - set(counts))} of its {len(upload)}"
        )
    # The chunks were matched on the upload as it is now: the same values, not only the same IDs
    whole = raw[added].sort_values("record_id").reset_index(drop=True)
    for chunk in chunks:
        mine = chunk.records.sort_values("record_id").reset_index(drop=True)
        if not mine.equals(whole[whole["record_id"].isin(mine["record_id"])].reset_index(drop=True)):
            raise MergeError(f"the {added} records in {chunk.folder} are not those of the whole {added}.csv")
    if len({c.jev is None for c in chunks}) > 1:
        raise MergeError("jev_pairs.csv is in some chunks and not in others")
    # Each chunk scored the benchmark pairs itself, so scores can differ in the last digit and a pair at the cutoff
    # edge can be in one chunk's file only. Chunk 000's are used
    first = chunks[0].bench.set_index(["record_id_l", "record_id_r"])["match_probability"].astype(float)
    differing: set[tuple[str, str]] = set()
    other_keys: set[tuple[str, str]] = set()
    for chunk in chunks[1:]:
        other = chunk.bench.set_index(["record_id_l", "record_id_r"])["match_probability"].astype(float)
        other_keys |= set(other.index) ^ set(first.index)
        common = other.index.intersection(first.index)
        far = (other[common] - first[common]).abs().round(9) > BENCHMARK_TOLERANCE
        differing |= set(far[far].index)
    return len(differing), len(other_keys)


def pair_mode(score: dict[str, Any], name: str) -> str:
    """How a chunk scored a pair of sources. A score.json from before the fallback has no mode: trained."""
    return score["pairs"].get(name, {}).get("mode", "trained")


def as_links(rows: pd.DataFrame, group: str, cutoff: float) -> pd.DataFrame:
    """One chunk's rows for a pair of sources as links, each with its group (trained, borrowed, jev) and cutoff."""
    return rows.set_axis(["id1", "id2", "score", "pair"], axis=1).assign(group=group, cutoff=cutoff)


def one_to_one_each_cutoff(links: pd.DataFrame) -> pd.DataFrame:
    """Step 5 on links that each carry their own cutoff: drop those below it, then `one_to_one` (cutoff 0)."""
    return one_to_one(links[links["score"] >= links["cutoff"]], 0.0)


def stack(frames: list[pd.DataFrame], columns: list[str]) -> pd.DataFrame:
    """The rows of all the frames. Empty ones are left out: they would change the columns' dtypes."""
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)


def links_of(links: pd.DataFrame) -> set[tuple[str, str]]:
    return set(zip(links["id1"], links["id2"], strict=False))


def merge_one_to_one(parts: dict[str, list[pd.DataFrame]]) -> tuple[pd.DataFrame, int]:
    """Step 5 per pair of sources on all the chunks' links; also counts the links a chunk kept alone that it drops."""
    kept, dropped = [], 0
    for name in sorted(parts):
        clean = one_to_one_each_cutoff(pd.concat(parts[name], ignore_index=True))
        kept.append(clean)
        if len(parts[name]) > 1:
            alone = set().union(*(links_of(one_to_one_each_cutoff(f)) for f in parts[name]))
            dropped += len(alone - links_of(clean))
        log.info("Step 5: %s keeps %d links from %d chunks", name, len(clean), len(parts[name]))
    return stack(kept, LINK_COLUMNS), dropped


def same_or_mixed(values: list[Any]) -> Any:
    """The value all the chunks have, "mixed" if they differ, None if there are none."""
    unique = set(values)
    if len(unique) > 1:
        return "mixed"
    return unique.pop() if unique else None


def sum_training_pairs(values: list[list[int | None] | None]) -> list[int | None] | None:
    """Add the chunks' training pairs (one count per training pass) pass by pass; None if no chunk has any."""
    counts = [v for v in values if v]
    totals = []
    for passes in itertools.zip_longest(*counts):
        known = [n for n in passes if n is not None]
        totals.append(sum(known) if known else None)
    return totals or None


def pair_metrics(args: argparse.Namespace, chunks: list[Chunk], name: str) -> dict[str, Any]:
    """metrics.json's entry for a pair of sources: what its chunks agree on, and each chunk's own."""
    entries = []
    for chunk in chunks:
        info = chunk.score["pairs"].get(name, {})
        mode = pair_mode(chunk.score, name)
        entries.append(
            {
                "chunk": chunk.folder.name,
                "mode": mode,
                "borrowed_from": info.get("borrowed_from"),
                "cutoff": None if mode == "skipped" else link_cutoff(args, mode),
                "prior": info.get("prior"),
                "training_pairs": info.get("training_pairs"),
            }
        )
    # A chunk that did not score the pair has no say in it
    scored = [e for e in entries if e["mode"] != "skipped"]
    return {
        "mode": same_or_mixed([e["mode"] for e in scored]) or "skipped",
        "borrowed_from": same_or_mixed([e["borrowed_from"] for e in scored if e["borrowed_from"]]),
        "cutoff": same_or_mixed([e["cutoff"] for e in scored]),
        "prior": same_or_mixed([e["prior"] for e in scored]),
        "training_pairs": sum_training_pairs([e["training_pairs"] for e in scored]),
        "chunks": entries,
    }


def run_merge(
    args: argparse.Namespace,
    kinds: dict[str, str],
    raw: dict[str, pd.DataFrame],
    prepared: dict[str, pd.DataFrame],
    labels: dict[frozenset[str], bool],
) -> None:
    """Steps 5-7 on the pooled links of an upload's chunks, so one benchmark record can't join two upload records."""
    added = args.added_source
    if added not in raw:
        raise MergeError(f"--added-source {added} is not a source in {args.normalized_dir}: {sorted(raw)}")
    source = pd.concat([df[["record_id", "source"]] for df in raw.values()]).set_index("record_id")["source"]
    current = input_hashes(args, raw)
    # By folder name, so the order of --chunk-dirs does not matter
    folders = sorted((Path(d) for d in args.chunk_dirs), key=lambda d: (d.name, str(d)))
    chunks = [load_chunk(folder, args, raw, source, current) for folder in folders]
    differing, other_keys = check_chunks(chunks, raw, added)
    if differing or other_keys:
        log.warning(
            "Merge: %d benchmark pairs score differently and %d are in only some chunks; chunk 000's are used",
            differing,
            other_keys,
        )
    jev_run = chunks[0].jev is not None
    log.info(
        "Merge: %d chunks, %d %s records%s",
        len(chunks),
        len(raw[added]),
        added,
        ", with Jev" if jev_run else "",
    )

    # Step 5: each link keeps its chunk's mode and cutoff. Benchmark pairs come from the first chunk only.
    # In a Jev run Jev decides the upload's links: its Splink pairs go to pairs.csv and make none
    parts: dict[str, list[pd.DataFrame]] = {}
    jev_parts: dict[str, list[pd.DataFrame]] = {}
    for i, chunk in enumerate(chunks):
        scored = ([chunk.bench] if i == 0 else []) + ([] if jev_run else [chunk.upload])
        for name, rows in stack(scored, [*PAIR_COLUMNS, "pair"]).groupby("pair"):
            mode = pair_mode(chunk.score, name)
            if mode != "skipped":
                group = "borrowed" if mode == "borrowed" else "trained"
                parts.setdefault(name, []).append(as_links(rows, group, link_cutoff(args, mode)))
        if jev_run:
            for name, rows in chunk.jev.groupby("pair"):
                jev_parts.setdefault(name, []).append(as_links(rows, "jev", args.jev_cutoff))
    links, cross_one_to_one = merge_one_to_one(parts)
    columns = ["id1", "id2", "score", "pair"]
    jev_links = None
    if jev_run:
        jev_links, jev_cross = merge_one_to_one(jev_parts)
        # Named apart from the Splink links of the same pair, so step 6 counts them apart
        jev_links = jev_links.assign(pair=jev_links["pair"] + ":jev")
        cross_one_to_one += jev_cross

    # Step 6: trained links, then borrowed, then Jev's
    kept, dropped = keep_one_record_per_source(
        raw,
        links[links["group"] == "trained"][columns],
        links[links["group"] == "borrowed"][columns],
        jev_links[columns] if jev_links is not None else None,
    )
    log.info(
        "Step 6: dropped %d links that would put two records of one source in a cluster",
        sum(dropped.values()),
    )
    membership = build_clusters(raw, kept)
    # A link is dropped across chunks when the merge drops it but a chunk's own clusters kept it
    clusters = [
        pd.read_csv(chunk_file(c.folder, "matching/membership.csv"), dtype=str)
        .set_index("record_id")["cluster_id"]
        .to_dict()
        for c in chunks
    ]
    # In a Jev run `links` holds the benchmark links only: the chunks' clusters were built on Splink's upload links
    dropped_links = links_of(links) - links_of(kept)
    cross_one_per_source = sum(
        any(c.get(a) is not None and c.get(a) == c.get(b) for c in clusters) for a, b in dropped_links
    )

    metrics = {}
    for a, b in source_pairs(raw):
        name = f"{a}__{b}"
        # A pair with the upload has every chunk's say; a benchmark pair the first chunk's
        m = pair_metrics(args, chunks if added in (a, b) else chunks[:1], name)
        # Splink makes no links with the upload in a Jev run: the `jev` block below counts them
        if m["mode"] != "skipped" and not (jev_run and added in (a, b)):
            m["links_after_one_to_one"] = int((links["pair"] == name).sum())
            key = "borrowed_links_dropped" if m["mode"] == "borrowed" else "links_dropped_same_source"
            m[key] = dropped.get(name, 0)
        if jev_links is not None and added in (a, b):
            # Jev decided these links: Splink's own mode and cutoff stay under splink_*
            m["splink_mode"], m["splink_cutoff"] = m["mode"], m["cutoff"]
            m["mode"], m["cutoff"] = "jev", args.jev_cutoff
            m["jev"] = {
                "cutoff": args.jev_cutoff,
                "links_after_one_to_one": int((jev_links["pair"] == f"{name}:jev").sum()),
                "links_dropped_same_source": dropped.get(f"{name}:jev", 0),
            }
        metrics[name] = m

    # Step 7: pairs.csv holds Splink's probabilities even in a Jev run
    pairs = stack([chunks[0].bench, *(c.upload for c in chunks)], PAIR_COLUMNS).sort_values(
        ["record_id_l", "record_id_r"]
    )
    membership.to_csv(args.out_dir / "membership.csv", index=False)
    pairs[PAIR_COLUMNS].to_csv(args.out_dir / "pairs.csv", index=False)
    outputs = ["pairs.csv", "membership.csv", "metrics.json", "merge.json"]
    chunk_files = [f"normalized/{added}.csv"] + [
        f"matching/{f}" for f in ("score.json", "pairs.csv", "membership.csv")
    ]
    if jev_run:
        jev_all = stack([c.jev for c in chunks], PAIR_COLUMNS).sort_values(["record_id_l", "record_id_r"])
        jev_all[PAIR_COLUMNS].to_csv(args.out_dir / "jev_pairs.csv", index=False)
        outputs.append("jev_pairs.csv")
        chunk_files.append("matching/jev_pairs.csv")
    else:
        (args.out_dir / "jev_pairs.csv").unlink(missing_ok=True)
    checks = {"block": None, "score": None, "cluster": cluster_check(labels, membership)}
    write_json(args.out_dir / "metrics.json", {**metrics, "validation_checks": checks})
    write_json(
        args.out_dir / "merge.json",
        {
            "chunks": len(chunks),
            "links_dropped_one_to_one_cross_chunk": cross_one_to_one,
            "links_dropped_one_per_source_cross_chunk": cross_one_per_source,
            "benchmark_pairs_differing": differing,
            "benchmark_pair_keys_differing": other_keys,
        },
    )
    write_manifest(
        args,
        raw,
        chunks[0].score,
        outputs,
        [c.folder / f for c in chunks for f in chunk_files],
        {"jev_cutoff": args.jev_cutoff} if jev_run else None,
    )
    log.info("Step 7: wrote %s in %s", ", ".join(outputs), args.out_dir)


# ---------------------------------------------------------------- main


def share_value(text):
    """A number in (0, 1], for argparse."""
    value = float(text)
    if not 0 < value <= 1:
        raise argparse.ArgumentTypeError(f"must be above 0 and at most 1, got {text}")
    return value


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "stage",
        nargs="?",
        default="all",
        choices=("all", *STAGES, "merge"),
        help="which stage to run (default: all three in order; merge: the chunks of one upload)",
    )
    ap.add_argument("--normalized-dir", default=str(NORMALIZED_DIR))
    ap.add_argument("--schema", default=str(SCHEMA_PATH), help="target_schema.json with the attribute types")
    ap.add_argument(
        "--cutoff",
        type=float,
        default=DEFAULT_CUTOFF,
        help="keep and link pairs at or above this match probability (default %(default)s)",
    )
    ap.add_argument(
        "--min-training-pairs",
        type=int,
        default=DEFAULT_MIN_TRAINING_PAIRS,
        help="score: fewest pairs each training pass must see for a pair to count as trained; 0 turns "
        "the size and untrained-level checks off (default %(default)s)",
    )
    ap.add_argument(
        "--match-share",
        type=share_value,
        default=DEFAULT_MATCH_SHARE,
        help="score: share of a borrowing source's records expected in the other source "
        "(default %(default)s)",
    )
    ap.add_argument(
        "--borrowed-cutoff",
        type=share_value,
        default=DEFAULT_BORROWED_CUTOFF,
        help="cluster: link pairs scored with a borrowed model at or above this, never below --cutoff "
        "(default %(default)s)",
    )
    ap.add_argument(
        "--labels-dir",
        default=str(LABELS_DIR),
        help="folder with MaDI's labelled *_val.csv pairs, for the read-only checks (skipped if absent)",
    )
    ap.add_argument("--out-dir", default=str(OUTPUT_DIR))
    ap.add_argument(
        "--chunk-dirs",
        nargs="+",
        default=None,
        metavar="DIR",
        help="merge: the chunks' folders, each with normalized/ and matching/ (what `all` wrote for the chunk)",
    )
    ap.add_argument(
        "--added-source", default=None, help="merge: the source the chunks split (its CSV name, without .csv)"
    )
    ap.add_argument(
        "--jev-cutoff",
        type=share_value,
        default=DEFAULT_JEV_CUTOFF,
        help="merge: link Jev's pairs (jev_pairs.csv in the chunks) at or above this (default %(default)s)",
    )
    ap.add_argument(
        "--model-store",
        default=None,
        help="score: folder of saved models; a pair whose model is there is scored with it instead of "
        "trained, and a newly trained model is saved there (default: off, train every pair)",
    )
    ap.add_argument(
        "--retrain",
        action="store_true",
        help="score: train every pair even if its model is saved, and save the new models",
    )
    ap.add_argument(
        "--workers",
        type=int,
        default=1,
        help="score: how many pairs of sources to train at once, each in its own process; 0: one per "
        "pair to train, at most one per CPU and one per 8 GiB of memory (default %(default)s: one at a "
        "time). Each large pair peaks at about 8 GiB, so give the machine that much per worker",
    )
    ap.add_argument(
        "--wandb",
        action="store_true",
        help="score: log each newly saved model to Weights & Biases (needs --model-store)",
    )
    args = ap.parse_args(argv)
    args.out_dir = Path(args.out_dir)
    if args.workers < 0:
        ap.error("--workers must be 0 (one per pair to train) or more")
    if args.stage == "merge" and not (args.chunk_dirs and args.added_source):
        ap.error("merge needs --chunk-dirs and --added-source")
    if args.wandb and not args.model_store:
        ap.error("--wandb logs the models saved in --model-store: give --model-store too")
    if args.retrain and not args.model_store:
        ap.error(
            "--retrain replaces the models saved in --model-store: give --model-store too (without it, "
            "every pair is trained anyway)"
        )
    args.out_dir.mkdir(parents=True, exist_ok=True)

    # Log to the screen and run.log; `all` starts a fresh run.log, a single stage adds to it. PyDI and Splink log
    # every step; keep their warnings, and this script's INFO lines
    setup_logging(args.out_dir, "w" if args.stage in ("all", "merge") else "a")
    log.info("=== matching %s (cutoff %s)", args.stage, args.cutoff)

    # Every stage needs the sources (steps 1-2); they take about a second to load
    kinds = load_attribute_kinds(args.schema)
    raw, prepared = load_sources(args.normalized_dir, kinds)
    labels = load_labels(args.labels_dir)
    if not labels:
        log.info("  no labelled pairs in %s: skipping the checks", args.labels_dir)

    stages = {"block": run_block, "score": run_score, "cluster": run_cluster, "merge": run_merge}
    try:
        for stage in STAGES if args.stage == "all" else (args.stage,):
            stages[stage](args, kinds, raw, prepared, labels)
    except MergeError as e:
        log.error("merge: %s", e)
        sys.exit(2)


if __name__ == "__main__":
    main()
