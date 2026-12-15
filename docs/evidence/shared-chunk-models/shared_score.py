"""Run the matching CLI with its score stage replaced by inference from one job-local fit."""

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "containers/matching"))
import cli


def score_frozen(fit, args, kinds, raw, prepared, labels):
    fitted = cli.read_json(fit / "score.json")
    hashes = cli.input_hashes(args, raw)
    cli.check_inputs(cli.read_json(args.out_dir / "block.json"), hashes, "block")
    fixed = {k: v for k, v in hashes.items() if k != "dbpedia_hard.csv"}
    cli.check_inputs(
        fitted,
        {**fixed, "dbpedia_hard.csv": fitted["inputs"]["dbpedia_hard.csv"]},
        "fit",
    )
    candidates = cli.read_pairs(
        args.out_dir / "candidates.csv", ["record_id_l", "record_id_r"]
    )
    sources = pd.concat([df.set_index("record_id")["source"] for df in raw.values()])
    models = args.out_dir / "models"
    models.mkdir()
    out, info = [], {}
    for a, b in cli.source_pairs(raw):
        name = f"{a}__{b}"
        meta = fitted["pairs"][name].copy()
        if meta["mode"] not in ("trained", "borrowed"):
            raise ValueError(f"Fixed experiment expects usable fit for {name}")
        model = cli.read_json(fit / "models" / f"{name}.json")
        if meta["mode"] == "borrowed":
            # Use the worker's existing prior for the actual sizes of the two scoring tables.
            prior = cli.borrowed_prior(len(raw[a]), len(raw[b]), args.match_share)
            model["probability_two_random_records_match"] = meta["prior"] = prior
        mask = (candidates["record_id_l"].map(sources) == a) & (
            candidates["record_id_r"].map(sources) == b
        )
        mine = candidates.loc[mask].reset_index(drop=True)
        pairs, linker = cli.score_with_model(
            a,
            b,
            prepared[a].copy(),
            prepared[b].copy(),
            kinds,
            mine,
            args.cutoff,
            model,
        )
        linker.misc.save_model_to_json(str(models / f"{name}.json"), overwrite=True)
        meta["pairs_at_or_above_cutoff"] = len(pairs)
        info[name] = meta
        out.append(pairs)
    pairs = pd.concat(out, ignore_index=True).sort_values(
        ["record_id_l", "record_id_r"]
    )
    pairs.to_csv(args.out_dir / "pairs.csv", index=False)
    cli.write_json(
        args.out_dir / "score.json",
        {
            "cutoff": args.cutoff,
            "min_training_pairs": args.min_training_pairs,
            "match_share": args.match_share,
            "inputs": hashes,
            "pairs": info,
            "check": cli.label_check("score", labels, cli.pair_set(pairs)),
        },
    )


if __name__ == "__main__":
    from functools import partial

    fit = Path(sys.argv[1])
    cli.run_score = partial(score_frozen, fit)
    cli.main(sys.argv[2:])
