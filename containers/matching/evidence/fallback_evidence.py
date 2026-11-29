"""Evidence for the borrowed-model fallback: how well a small new source is matched when no pair can train on it.

The new source is the first --n Forbes records that the benchmark's gold matches to a DBpedia record, plus five
made-up companies whose names share common words (bank, energy, motor, ...) with real ones. Forbes itself is left
out of the run, so no model in it has seen those records: matching trains DBpedia-FullContact and the new source's
two pairs borrow that model. The links are read from the clusters (what fusion and the reviewer see) and scored
against the gold matches.

    cd containers/matching && uv run --locked python evidence/fallback_evidence.py --n 20 --out-dir /tmp/fallback
"""

import argparse
import json
import logging
import shutil
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # containers/matching, for cli.py
import cli

REPO = Path(__file__).resolve().parents[3]
DATA = REPO / "data"
BASE_INPUT = DATA / "raw/madi/use cases/companies/base/input"
SCHEMA = BASE_INPUT / "schemamatching/target_schema.json"
GOLD = {
    "dbpedia": BASE_INPUT / "entitymatching/forbes_2_dbpedia_all.csv",
    "fullcontact": BASE_INPUT / "entitymatching/forbes_2_fullcontact_all.csv",
}
MADE_UP = [
    ("Blue Harbor Bank", "United States", "Banks"),
    ("Pinecrest Energy Holdings", "United States", "Oil & Gas"),
    ("Northwind Motor Group", "Germany", "Automobiles"),
    ("Contoso Pharmaceuticals", "Switzerland", "Pharmaceuticals"),
    ("Sakura Steel Industries", "Japan", "Metals & Mining"),
]


def gold_positives(path):
    gold = pd.read_csv(path, header=None, names=["forbes", "other", "label"], dtype=str)
    return set(
        gold.loc[gold["label"].str.strip().str.lower() == "true", ["forbes", "other"]].itertuples(
            index=False, name=None
        )
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=20, help="Forbes records in the new source")
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args(argv)

    normalized = args.out_dir / "normalized"
    if args.out_dir.exists():
        shutil.rmtree(args.out_dir)
    normalized.mkdir(parents=True)
    for source in ("dbpedia", "fullcontact"):
        shutil.copy(DATA / "normalized" / f"{source}.csv", normalized / f"{source}.csv")

    positives = {source: gold_positives(path) for source, path in GOLD.items()}
    forbes = pd.read_csv(DATA / "normalized/forbes.csv", dtype=str, keep_default_na=False)
    with_dbpedia = {f for f, _ in positives["dbpedia"]}
    chosen = forbes[forbes["record_id"].isin(with_dbpedia)].sort_values("record_id").head(args.n)
    made_up = pd.DataFrame(
        [
            {"record_id": f"made_up:{i}", "name": name, "country": country, "industry": industry}
            for i, (name, country, industry) in enumerate(MADE_UP, start=1)
        ]
    )
    upload = pd.concat([chosen, made_up], ignore_index=True).fillna("").assign(source="upload")
    upload.to_csv(normalized / "upload.csv", index=False)

    cli.main(
        ["--normalized-dir", str(normalized), "--schema", str(SCHEMA), "--out-dir", str(args.out_dir / "out")]
    )
    logging.disable(logging.CRITICAL)
    metrics = json.loads((args.out_dir / "out/metrics.json").read_text())
    membership = pd.read_csv(args.out_dir / "out/membership.csv", dtype=str, keep_default_na=False)

    print(
        f"\nNew source: {len(chosen)} Forbes records with a gold DBpedia match, {len(made_up)} made-up companies"
    )
    print("Pairs:")
    for pair, m in sorted((p, m) for p, m in metrics.items() if "__" in p):  # skip validation_checks
        detail = (
            f"borrowed from {m['borrowed_from']}, prior {m['prior']:.3g}, cutoff {m['cutoff']}, "
            f"links {m['links_after_one_to_one']}, dropped {m.get('borrowed_links_dropped', 0)}"
            if m["mode"] == "borrowed"
            else f"training pairs {m['training_pairs']}, cutoff {m.get('cutoff')}"
        )
        print(f"  {pair}: {m['mode']}; {detail}" + (f"; reason: {m['reason']}" if m.get("reason") else ""))

    cluster = membership.set_index("record_id")["cluster_id"]
    members = membership.groupby("cluster_id")
    uploaded = set(chosen["record_id"])
    print("Links of the uploaded Forbes records, read from the clusters, against the gold matches:")
    for source in ("dbpedia", "fullcontact"):
        linked = set()
        for rid in uploaded:
            group = members.get_group(cluster[rid])
            linked |= {(rid, other) for other in group.loc[group["source"] == source, "record_id"]}
        expected = {(f, o) for f, o in positives[source] if f in uploaded}
        correct = linked & expected
        precision = len(correct) / len(linked) if linked else float("nan")
        recall = len(correct) / len(expected) if expected else float("nan")
        print(
            f"  upload-{source}: {len(linked)} links, {len(correct)} correct, {len(expected)} gold matches; "
            f"precision {precision:.2f}, recall {recall:.2f}"
        )
    print("Made-up companies:")
    for rid, (name, *_) in zip(made_up["record_id"], MADE_UP, strict=True):
        group = members.get_group(cluster[rid])
        others = group[group["record_id"] != rid]
        names = pd.concat(
            [
                pd.read_csv(normalized / f"{s}.csv", dtype=str, keep_default_na=False)
                for s in ("dbpedia", "fullcontact")
            ]
        ).set_index("record_id")["name"]
        partners = [
            f"{names.get(o, o)} ({s})" for o, s in zip(others["record_id"], others["source"], strict=True)
        ]
        print(f"  {name}: " + (f"linked to {', '.join(partners)}" if partners else "alone (not linked)"))


if __name__ == "__main__":
    main()
