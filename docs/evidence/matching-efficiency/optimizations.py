"""Experimental hooks for serial chunks. Cache files belong to one measured run."""

import atexit
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import duckdb

UPLOAD = "dbpedia_hard"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def store_frame(path, frame):
    with duckdb.connect(config={"threads": "1"}) as con:
        con.register("frame", frame)
        con.execute("COPY frame TO ? (FORMAT PARQUET, COMPRESSION SNAPPY)", [str(path)])


def load_frame(path):
    with duckdb.connect(config={"threads": "1"}) as con:
        return con.execute("SELECT * FROM read_parquet(?)", [str(path)]).fetchdf()


def install(cli, arm, out, argv):
    def option(key):
        return Path(argv[argv.index(key) + 1])

    normalized = option("--normalized-dir")
    chunk = option("--out-dir")
    early = arm in {"early", "both"}
    reuse = arm in {"reuse", "both"}
    cache = out / "reference-cache"
    events = {"early_rejections": {}, "block_hits": {}, "score_hits": {}}
    atexit.register(
        lambda: (chunk / "events.json").write_text(json.dumps(events, indent=2) + "\n")
    )
    block = cli.candidate_pairs
    fit = cli.train_and_score
    score = cli.score_with_model
    if reuse:
        cache.mkdir(exist_ok=True)
        # These inputs and the actual fitted model must match for a reference score hit.
        common = [
            cli.sha256(Path(cli.__file__)),
            cli.sha256(option("--schema")),
            cli.SEED,
            cli.U_SAMPLE_PAIRS,
            version("duckdb"),
            version("splink"),
        ]
        source_hash = {
            p.stem: cli.sha256(p)
            for p in normalized.glob("*.csv")
            if p.stem not in {UPLOAD, "schema_mapping"}
        }

    def cache_path(kind, a, b, *settings):
        key = fingerprint(
            [kind, a, b, source_hash[a], source_hash[b], common, settings]
        )
        return cache / (key + ".parquet")

    def candidates(left, right, col=cli.BLOCK_COL):
        a, b = left["source"].iat[0], right["source"].iat[0]
        if UPLOAD in (a, b):
            return block(left, right, col)
        path = cache_path("candidates", a, b, col)
        if path.exists():
            rows = load_frame(path)
            events["block_hits"][f"{a}__{b}"] = len(rows)
            return rows
        rows = block(left, right, col)
        store_frame(path, rows)
        return rows

    def train(a, b, left, right, kinds, pairs, cutoff):
        if early and UPLOAD in (a, b):
            # A sum of products counts the cross-source pairs with equal, non-null keys.
            col = cli.BLOCK_COL
            count = int(
                left[col]
                .value_counts()
                .mul(right[col].value_counts(), fill_value=0)
                .sum()
            )
            if count < cli.DEFAULT_MIN_TRAINING_PAIRS:
                settings = cli.build_pair_settings(left, right, kinds)
                train_col = settings["train_col"]
                second = None
                if train_col:

                    def second_counts(frame):
                        return frame.groupby(
                            [frame[train_col], frame[col].str[:3]]
                        ).size()

                    second = int(
                        second_counts(left)
                        .mul(second_counts(right), fill_value=0)
                        .sum()
                    )
                counts = [count, second]
                events["early_rejections"][f"{a}__{b}"] = counts
                return (
                    None,
                    None,
                    {"training_pairs": counts, "untrained_levels": None, "prior": None},
                )
        rows, linker, info = fit(a, b, left, right, kinds, pairs, cutoff)
        if (
            reuse
            and UPLOAD not in (a, b)
            and cli.training_verdict(
                info["training_pairs"],
                info["untrained_levels"],
                None,
                cli.DEFAULT_MIN_TRAINING_PAIRS,
            )
            is None
        ):
            path = cache_path("scores", a, b, cutoff, linker.misc.save_model_to_json())
            store_frame(path, rows)
        return rows, linker, info

    def with_model(a, b, left, right, kinds, pairs, cutoff, model):
        if UPLOAD in (a, b):
            return score(a, b, left, right, kinds, pairs, cutoff, model)
        path = cache_path("scores", a, b, cutoff, model)
        if path.exists():
            events["score_hits"][f"{a}__{b}"] = len(pairs)
            return load_frame(path), cli.SavedModel(model)
        rows, linker = score(a, b, left, right, kinds, pairs, cutoff, model)
        store_frame(path, rows)
        return rows, linker

    cli.train_and_score = train
    if reuse:
        cli.candidate_pairs = candidates
        cli.score_with_model = with_model
