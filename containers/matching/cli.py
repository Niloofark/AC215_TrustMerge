"""TrustMerge matching, in three stages that can run one at a time:

    python cli.py block    [options]   Steps 1-3: load sources, list candidate pairs  -> candidates.csv
    python cli.py score    [options]   Step 4:    train Splink, score the candidates   -> pairs.csv, models/
    python cli.py cluster  [options]   Steps 5-7: one-to-one links, then clusters      -> membership.csv, metrics.json
    python cli.py [all]    [options]   all three in order (what Compose runs)

    Step 1: read the attribute types from the target schema
    Step 2: load every normalized CSV; each one is a source
    Step 3: for each pair of sources, list candidate pairs: records whose names share a word [from MaDI P1]
    Step 4: train each pair's Splink model without labels and score its candidates
    Step 5: keep pairs at or above --cutoff, then one-to-one cleanup (PyDI) [from MaDI P1]
    Step 6: join the links into clusters (connected components) [from MaDI P1]
    Step 7: write membership.csv, metrics.json, manifest.json

Each stage reads the previous stage's files from --out-dir, so a change to scoring reruns only `score` and
`cluster`, and a stricter cutoff reruns only `cluster` (seconds, no retraining).

Nothing here knows the sources: every CSV in --normalized-dir is a source, named after its file, and what to
compare comes from the column types in target_schema.json. No labels and no LLM are used to match. If MaDI's
labelled validation pairs are present (--labels-dir), each stage also prints how many true pairs it kept: a
read-only check that never feeds back into matching.

Comments marked [from MaDI P1] copy MaDI-Bench's human-designed PyDI pipeline; everything else is ours.

Outputs in --out-dir (fusion reads membership.csv and pairs.csv with --clusters pipeline):
    candidates.csv   record_id_l, record_id_r              every pair that shares a name word      (block)
    pairs.csv        record_id_l, record_id_r, match_probability   candidates scored >= --cutoff   (score)
    models/          each pair's trained Splink model, to inspect its weights                     (score)
    membership.csv   record_id, source, cluster_id         every record once; unlinked ones alone  (cluster)
    metrics.json     per pair: columns, candidates, category weights, links; plus the label checks (cluster)
    manifest.json    versions, parameters and the sha256 of every file read and written            (cluster)
    block.json, score.json   each stage's own report, which cluster gathers into metrics.json
    run.log          the log of every stage since the last `all`
"""

import argparse
import hashlib
import itertools
import json
import logging
import os
import re
from importlib.metadata import version
from pathlib import Path

import networkx as nx
import pandas as pd
import splink.comparison_level_library as cll
from PyDI.entitymatching import GreedyOneToOneMatchingAlgorithm
from splink import DuckDBAPI, Linker, SettingsCreator, block_on
from splink.comparison_library import CustomComparison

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

STAGES = ("block", "score", "cluster")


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
        log.info("  %s: %d records, attributes %s", path.stem, len(df),
                 [c for c in df.columns if c in kinds])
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
    word_jaccard = (f'len(list_intersect("{col}_words_l", "{col}_words_r")) / '
                    f'len(list_distinct(list_concat("{col}_words_l", "{col}_words_r")))')
    other = cll.ElseLevel()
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


def build_pair_settings(left, right, kinds):
    """Comparisons and blocking for one pair of sources, chosen from the columns both of them have."""
    # Columns both sources have and fill in
    shared = [c for c in kinds if c in left.columns and c in right.columns
              and coverage(left, c) > 0 and coverage(right, c) > 0]
    # [from MaDI P1] block on the name column, which every source must have
    if BLOCK_COL not in shared:
        raise ValueError(f"both sources need a filled-in {BLOCK_COL!r} column to block on")

    # Category weights measured from identical-name pairs, not learned (see same_name_mismatch_rate)
    rates = {c: same_name_mismatch_rate(left, right, c) for c in shared if kinds[c] == "category"}
    comparisons = [comparison(c, kinds[c], rates.get(c)) for c in shared]
    # A second column to block on during training, so EM can also learn the block column's weights
    categories = [c for c in shared if kinds[c] == "category"]
    train_col = max(categories, key=lambda c: min(coverage(left, c), coverage(right, c))) if categories else None
    return {"shared": shared, "block_col": BLOCK_COL, "train_col": train_col,
            "comparisons": comparisons, "category_mismatch_rates": rates}


def quiet_splink():
    """Splink logs every training step at INFO; keep only its warnings."""
    for name in list(logging.root.manager.loggerDict):
        if name.startswith("splink"):
            logging.getLogger(name).setLevel(logging.WARNING)


def train_and_score(a, b, left, right, kinds, candidates, cutoff):
    """Fit one Splink model for the pair (a, b) without labels and score its candidate pairs (step 3's list)."""
    settings = build_pair_settings(left, right, kinds)
    block = settings["block_col"]
    log.info("Step 4: %s-%s compares %s; category mismatch rates %s", a, b, settings["shared"],
             settings["category_mismatch_rates"])
    # First three letters, a tighter key for unsupervised training (see below)
    for df in (left, right):
        df[f"{block}_prefix"] = df[block].str[:3]
    # Each record lists the candidate pairs it is in, so Splink compares exactly step 3's pairs
    ids = pd.Series(range(len(candidates)))
    for df, side in ((left, "record_id_l"), (right, "record_id_r")):
        lists = df["unique_id"].map(ids.groupby(candidates[side].values).agg(list))
        df["candidate_ids"] = [v if isinstance(v, list) else [] for v in lists]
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
            # Two records are compared if they share a candidate pair id, i.e. exactly the pairs in candidates.csv
            blocking_rules_to_generate_predictions=[block_on("candidate_ids", arrays_to_explode=["candidate_ids"])],
            retain_intermediate_calculation_columns=False,
        ),
        # One Splink model per pair, run on DuckDB (in-memory, no setup)
        db_api=DuckDBAPI(),
        input_table_aliases=[a, b],
    )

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
            block_on(settings["train_col"], f"{block}_prefix"))

    # Score the candidates and keep those at or above the cutoff
    # (Splink can't take a threshold of 1, which it turns into an infinite match weight; filter that case here)
    scored = linker.inference.predict(threshold_match_probability=min(cutoff, 0.999)).as_pandas_dataframe()
    scored = scored[scored["match_probability"] >= cutoff]
    # Keep the left record from source a, whichever way round Splink returned it
    flip = scored["source_l"] != a
    pairs = pd.DataFrame({
        "record_id_l": scored["unique_id_l"].where(~flip, scored["unique_id_r"]),
        "record_id_r": scored["unique_id_r"].where(~flip, scored["unique_id_l"]),
        "match_probability": scored["match_probability"].astype(float).round(6),
    })
    log.info("  %d of %d candidates scored >= %s", len(pairs), len(candidates), cutoff)
    info = {"compared_columns": settings["shared"], "blocking_column": block,
            "category_mismatch_rates": settings["category_mismatch_rates"],
            "pairs_at_or_above_cutoff": len(pairs)}
    return pairs, linker, info


# ---------------------------------------------------------------- Step 5: one-to-one links


def one_to_one(pairs, cutoff):
    """PyDI's greedy one-to-one cleanup on the pairs at or above the cutoff. [from MaDI P1]

    pairs: id1, id2, score. Strongest first; each record keeps only its best link to the other source."""
    # Fixed order, so ties break the same way every run; PyDI expects a "notes" column
    kept = pairs[pairs["score"] >= cutoff].sort_values(["score", "id1", "id2"], ascending=[False, True, True])
    kept = kept.assign(notes="")
    if kept.empty:
        return kept
    return GreedyOneToOneMatchingAlgorithm().cluster(kept)


# ---------------------------------------------------------------- Step 6: clusters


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


# ---------------------------------------------------------------- Label checks (read-only)


def load_labels(labels_dir):
    """MaDI's labelled validation pairs as {frozenset(id1, id2): is_match}, or {} if there are none."""
    files = sorted(Path(labels_dir).glob(LABEL_FILES)) if labels_dir and Path(labels_dir).is_dir() else []
    labels = {}
    for path in files:
        df = pd.read_csv(path, header=None, names=["id1", "id2", "label"], dtype=str)
        for a, b, label in df.itertuples(index=False):
            labels[frozenset((a, b))] = str(label).strip().lower() in ("true", "1")
    return labels


def label_check(stage, labels, kept):
    """Log and return how many labelled true pairs `kept` (a set of frozensets) still holds after a stage."""
    if not labels:
        return None
    true = [p for p, is_match in labels.items() if is_match]
    hits = sum(p in kept for p in true)
    false_hits = sum(p in kept for p, is_match in labels.items() if not is_match)
    log.info("  check (validation labels, not used to match): %s keeps %d of %d true pairs (%.3f); "
             "%d labelled non-matches", stage, hits, len(true), hits / len(true), false_hits)
    return {"true_pairs_kept": hits, "true_pairs": len(true), "share": round(hits / len(true), 4),
            "labelled_non_matches_kept": false_hits}


def pair_set(df):
    """The pairs of a pairs/candidates table as unordered {id, id} sets, to compare with the labels."""
    return set(map(frozenset, zip(df["record_id_l"], df["record_id_r"])))


# ---------------------------------------------------------------- Files


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def read_json(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found: run the earlier stage first (python cli.py all runs them all)")
    return json.loads(path.read_text())


def read_pairs(path, columns):
    if not Path(path).is_file():
        raise FileNotFoundError(f"{path} not found: run the earlier stage first (python cli.py all runs them all)")
    return pd.read_csv(path, dtype={c: str for c in columns if c.startswith("record_id")})[columns]


# ---------------------------------------------------------------- Stages


def run_block(args, kinds, raw, prepared, labels):
    """Steps 1-3: write candidates.csv (every cross-source pair that shares a name word) and block.json."""
    log.info("Step 3: list candidate pairs (names share a word)")
    out, report = [], {}
    for a, b in source_pairs(raw):
        pairs = candidate_pairs(prepared[a], prepared[b])
        report[f"{a}__{b}"] = {"candidate_pairs": len(pairs)}
        log.info("  %s-%s: %d candidate pairs", a, b, len(pairs))
        out.append(pairs)
    candidates = pd.concat(out, ignore_index=True)
    candidates.to_csv(args.out_dir / "candidates.csv", index=False)
    write_json(args.out_dir / "block.json",
               {"pairs": report, "check": label_check("block", labels, pair_set(candidates))})


def run_score(args, kinds, raw, prepared, labels):
    """Step 4: train one Splink model per pair of sources, score its candidates, write pairs.csv and models/."""
    candidates = read_pairs(args.out_dir / "candidates.csv", ["record_id_l", "record_id_r"])
    (args.out_dir / "models").mkdir(exist_ok=True)
    source = pd.concat([df[["record_id", "source"]] for df in raw.values()]).set_index("record_id")["source"]
    out, report = [], {}
    for a, b in source_pairs(raw):
        name = f"{a}__{b}"
        mine = candidates[(candidates["record_id_l"].map(source) == a) & (candidates["record_id_r"].map(source) == b)]
        pairs, linker, info = train_and_score(a, b, prepared[a].copy(), prepared[b].copy(), kinds,
                                              mine.reset_index(drop=True), args.cutoff)
        linker.misc.save_model_to_json(str(args.out_dir / "models" / f"{name}.json"), overwrite=True)
        report[name] = info
        out.append(pairs)
    pairs = pd.concat(out, ignore_index=True).sort_values(["record_id_l", "record_id_r"])
    pairs.to_csv(args.out_dir / "pairs.csv", index=False)
    write_json(args.out_dir / "score.json", {"cutoff": args.cutoff, "pairs": report,
                                            "check": label_check("score", labels, pair_set(pairs))})


def run_cluster(args, kinds, raw, prepared, labels):
    """Steps 5-7: one-to-one links at --cutoff, clusters, then membership.csv, metrics.json and manifest.json."""
    scored = read_json(args.out_dir / "score.json")
    if args.cutoff < scored["cutoff"]:
        raise ValueError(f"--cutoff {args.cutoff} is below the {scored['cutoff']} that pairs.csv was scored at: "
                         f"rerun `python cli.py score --cutoff {args.cutoff}` first")
    blocked = read_json(args.out_dir / "block.json")
    pairs = read_pairs(args.out_dir / "pairs.csv", ["record_id_l", "record_id_r", "match_probability"])
    source = pd.concat([df[["record_id", "source"]] for df in raw.values()]).set_index("record_id")["source"]

    # Step 5: one-to-one within each pair of sources
    links, metrics = [], {}
    for a, b in source_pairs(raw):
        name = f"{a}__{b}"
        mine = pairs[(pairs["record_id_l"].map(source) == a) & (pairs["record_id_r"].map(source) == b)]
        clean = one_to_one(mine.set_axis(["id1", "id2", "score"], axis=1), args.cutoff)
        log.info("Step 5: %s-%s keeps %d links at cutoff %s", a, b, len(clean), args.cutoff)
        links.append(clean[["id1", "id2", "score"]])
        metrics[name] = {**blocked["pairs"].get(name, {}), **scored["pairs"].get(name, {}),
                         "cutoff": args.cutoff, "links_after_one_to_one": len(clean)}
    # Step 6
    membership = build_clusters(raw, pd.concat(links, ignore_index=True))

    # Label checks: same cluster counts as matched, as fusion sees it
    cluster = membership.set_index("record_id")["cluster_id"].to_dict()
    together = {p for p in labels if len(p) == 2 and None not in (ids := [cluster.get(r) for r in p])
                and ids[0] == ids[1]}
    checks = {"block": blocked.get("check"), "score": scored.get("check"),
              "cluster": label_check("cluster (same cluster)", labels, together)}

    # Step 7
    membership.to_csv(args.out_dir / "membership.csv", index=False)
    write_json(args.out_dir / "metrics.json", {**metrics, "validation_checks": checks})
    write_manifest(args, raw)
    log.info("Step 7: wrote membership.csv, metrics.json, manifest.json in %s", args.out_dir)


def write_manifest(args, raw):
    """manifest.json: versions, settings and file hashes, to trace a result back."""
    inputs = [Path(args.schema)] + [Path(args.normalized_dir) / f"{s}.csv" for s in raw]
    outputs = [args.out_dir / f for f in ("candidates.csv", "pairs.csv", "membership.csv", "metrics.json")]
    write_json(args.out_dir / "manifest.json", {
        "container": "matching",
        "git_sha": os.environ.get("GIT_SHA", ""),
        "versions": {p: version(p) for p in ("splink", "duckdb", "uma-pydi", "pandas")},
        "params": {"cutoff": args.cutoff, "min_same_name_pairs": MIN_SAME_NAME_PAIRS,
                   "u_sample_pairs": U_SAMPLE_PAIRS, "seed": SEED},
        "inputs": {str(p): sha256(p) for p in inputs},
        "outputs": {str(p): sha256(p) for p in outputs},
    })


# ---------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", nargs="?", default="all", choices=("all", *STAGES),
                    help="which stage to run (default: all three in order)")
    ap.add_argument("--normalized-dir", default=str(NORMALIZED_DIR))
    ap.add_argument("--schema", default=str(SCHEMA_PATH), help="target_schema.json with the attribute types")
    ap.add_argument("--cutoff", type=float, default=DEFAULT_CUTOFF,
                    help="keep and link pairs at or above this match probability (default %(default)s)")
    ap.add_argument("--labels-dir", default=str(LABELS_DIR),
                    help="folder with MaDI's labelled *_val.csv pairs, for the read-only checks (skipped if absent)")
    ap.add_argument("--out-dir", default=str(OUTPUT_DIR))
    args = ap.parse_args(argv)
    args.out_dir = Path(args.out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    # Log to the screen and run.log; `all` starts a fresh run.log, a single stage adds to it
    log_file = logging.FileHandler(args.out_dir / "run.log", mode="w" if args.stage == "all" else "a")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[log_file, logging.StreamHandler()], force=True)
    # PyDI and Splink log every step; keep their warnings, and this script's INFO lines
    logging.getLogger().setLevel(logging.WARNING)
    log.setLevel(logging.INFO)
    quiet_splink()
    log.info("=== matching %s (cutoff %s)", args.stage, args.cutoff)

    # Every stage needs the sources (steps 1-2); they take about a second to load
    kinds = load_attribute_kinds(args.schema)
    raw, prepared = load_sources(args.normalized_dir, kinds)
    labels = load_labels(args.labels_dir)
    if not labels:
        log.info("  no labelled pairs in %s: skipping the checks", args.labels_dir)

    stages = {"block": run_block, "score": run_score, "cluster": run_cluster}
    for stage in STAGES if args.stage == "all" else (args.stage,):
        stages[stage](args, kinds, raw, prepared, labels)


if __name__ == "__main__":
    main()
