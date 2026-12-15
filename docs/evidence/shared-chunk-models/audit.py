"""Check the fitted models and compare final DBpedia assignments for both measured arms."""

import csv
import json
import sys
from pathlib import Path


def assigned(folder):
    with (folder / "merged/membership.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    dbpedia = {
        r["cluster_id"]: r["record_id"] for r in rows if r["source"] == "dbpedia"
    }
    return {
        r["record_id"]: dbpedia.get(r["cluster_id"])
        for r in rows
        if r["source"] == "dbpedia_hard"
    }


def audit(job):
    shared = job / "shared"
    fitted = shared / "fit"
    fit_info = json.loads((fitted / "score.json").read_text())["pairs"]
    chunks = sorted(shared.glob("[0-9][0-9][0-9]/matching"))
    assert [c.parent.name for c in chunks] == sorted(
        c.name for c in (job / "chunks").iterdir()
    )
    checked = 0
    for chunk in chunks:
        scored = json.loads((chunk / "score.json").read_text())
        for pair, info in fit_info.items():
            reference = json.loads((fitted / "models" / f"{pair}.json").read_text())
            actual = json.loads((chunk / "models" / f"{pair}.json").read_text())
            assert actual["comparisons"] == reference["comparisons"], (chunk.name, pair)
            assert scored["pairs"][pair]["mode"] == info["mode"]
            if info["mode"] == "trained":
                assert (
                    actual["probability_two_random_records_match"]
                    == reference["probability_two_random_records_match"]
                )
            checked += 1
    before, after = assigned(job / "baseline"), assigned(shared)
    assert before and before.keys() == after.keys()
    return {
        "upload_rows": len(before),
        "changed_dbpedia_assignment": sum(before[k] != after[k] for k in before),
        "fitted_pair_models": len(fit_info),
        "chunks": len(chunks),
        "chunk_models_verified": checked,
    }


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))
