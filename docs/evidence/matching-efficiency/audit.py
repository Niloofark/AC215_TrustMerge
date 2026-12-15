"""Compare all outputs and trace known counterparts through the unmodified final merge."""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from copy import deepcopy
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

import pandas as pd
from run import ROOT, SCENARIO, SCHEMA, SOURCE

sys.path.insert(0, str(ROOT / "containers/matching"))
cli = import_module("cli")

PAIR = "dbpedia__dbpedia_hard"
STAGES = [
    "No direct candidate",
    "Below scoring cutoff",
    "Below link cutoff",
    "Lost one-to-one",
    "Cluster conflict",
    "Direct link kept",
]


def read(path):
    return json.loads(path.read_text())


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def chunks(arm):
    return sorted(arm.glob("[0-9][0-9][0-9]"))


def truth(upload):
    return upload.str.removeprefix(SOURCE + ":").str.removeprefix("timing-replay:")


def direct(rows, left, right):
    rhs = rows[right]
    return rows.loc[rhs.str.startswith(SOURCE + ":") & rows[left].eq(truth(rhs))]


def assignments(arm):
    membership = pd.read_csv(
        arm / "merged/membership.csv", dtype=str, keep_default_na=False
    )
    assert membership.record_id.is_unique
    db = membership[membership.source.eq("dbpedia")].set_index("cluster_id").record_id
    assert db.index.is_unique
    up = membership[membership.source.eq(SOURCE)].set_index("record_id")
    targets = up.cluster_id.map(db)
    return membership, set(db), targets


def benchmark_labels(membership):
    clusters = membership.set_index("record_id").cluster_id
    counts = Counter()
    for path in sorted((SCENARIO / "base/input/entitymatching").glob("*_val.csv")):
        with path.open(newline="") as f:
            for a, b, flag in csv.reader(f):
                label = (
                    "positive" if flag.strip().lower() in {"true", "1"} else "negative"
                )
                counts[label] += 1
                counts[label + "_linked"] += int(clusters.at[a] == clusters.at[b])
    return dict(counts)


def remerge(job, base, dest, borrowed_cutoff=None):
    args = [
        "merge",
        "--chunk-dirs",
        *map(str, chunks(base)),
        "--added-source",
        SOURCE,
        "--normalized-dir",
        str(job / "normalized"),
        "--schema",
        str(SCHEMA),
        "--labels-dir",
        str(job / "labels-empty"),
        "--out-dir",
        str(dest),
    ]
    if borrowed_cutoff is not None:
        args.extend(["--borrowed-cutoff", str(borrowed_cutoff)])
    cli.main(args)


def cutoff_sensitivity(job, base):
    results = {}
    for cutoff in (0.25, 0.5, 0.75):
        root = (
            base
            if cutoff == cli.DEFAULT_BORROWED_CUTOFF
            else job / f"sensitivity-{cutoff}"
        )
        if root != base:
            remerge(job, base, root / "merged", cutoff)
        membership, db, assigned = assignments(root)
        expected = truth(assigned.index.to_series())
        known = int(expected.isin(db).sum())
        right = int(assigned.eq(expected).sum())
        wrong = int(assigned.notna().sum()) - right
        results[str(cutoff)] = {
            "known": known,
            "correct": right,
            "wrong": wrong,
            "unmatched": int(assigned.isna().sum()),
            "benchmark_labels": benchmark_labels(membership),
        }
    return results


def trace(job, base):
    membership, db, assigned = assignments(base)
    recorded = {}
    original = cli.keep_one_record_per_source

    def snapshot(raw, trained, borrowed, jev=None):
        recorded["one_to_one"] = set(
            direct(pd.concat([trained, borrowed]), "id1", "id2").id2
        )
        kept, drops = original(raw, trained, borrowed, jev)
        recorded["kept"] = set(direct(kept, "id1", "id2").id2)
        return kept, drops

    cli.keep_one_record_per_source = snapshot
    audited = job / "audit-merge"
    try:
        remerge(job, base, audited)
    finally:
        cli.keep_one_record_per_source = original
    for f in ["pairs.csv", "membership.csv"]:
        assert sha(audited / f) == sha(base / "merged" / f)
    candidates, scored, eligible = set(), set(), set()
    for chunk in chunks(base):
        out = chunk / "matching"
        cand = cli.read_candidates(out / "candidates.parquet")
        candidates.update(direct(cand, "record_id_l", "record_id_r").record_id_r)
        rows = direct(
            pd.read_csv(
                out / "pairs.csv", dtype={"record_id_l": str, "record_id_r": str}
            ),
            "record_id_l",
            "record_id_r",
        )
        scored.update(rows.record_id_r)
        meta = read(out / "score.json")
        args = argparse.Namespace(
            cutoff=meta["cutoff"], borrowed_cutoff=cli.DEFAULT_BORROWED_CUTOFF
        )
        threshold = cli.link_cutoff(args, meta["pairs"][PAIR]["mode"])
        eligible.update(rows.loc[rows.match_probability.ge(threshold), "record_id_r"])
    expected = truth(assigned.index.to_series())
    known = set(expected.index[expected.isin(db)])
    correct = set(assigned.index[expected.eq(assigned)])
    wrong = set(assigned.dropna().index) - correct
    assert correct <= known and recorded["kept"] <= correct
    sets = [
        known,
        candidates,
        scored,
        eligible,
        recorded["one_to_one"],
        recorded["kept"],
        set(),
    ]
    matrix = {}
    for name, start, end in zip(STAGES, sets[:-1], sets[1:], strict=True):
        assert end <= start
        group = start - end
        matrix[name] = {
            "rows": len(group),
            "correct": len(group & correct),
            "wrong": len(group & wrong),
            "unmatched": len(group - correct - wrong),
        }
    assert sum(v["rows"] for v in matrix.values()) == len(known)
    return {
        "upload_rows": len(assigned),
        "known": len(known),
        "correct": len(correct),
        "wrong": len(wrong),
        "wrong_without_known_counterpart": len(wrong - known),
        "matrix": matrix,
        "benchmark_labels": benchmark_labels(membership),
    }


def differences(first, other):
    ref, test = (
        pd.read_csv(first).set_index(["record_id_l", "record_id_r"]),
        pd.read_csv(other).set_index(["record_id_l", "record_id_r"]),
    )
    assert ref.index.is_unique and test.index.is_unique
    common = ref.index.intersection(test.index)
    delta = (
        ref.loc[common, "match_probability"] - test.loc[common, "match_probability"]
    ).abs()
    return {
        "pair_ids_only_one_side": len(ref.index.symmetric_difference(test.index)),
        "changed_scores": int(delta.gt(0).sum()),
        "maximum_score_delta": float(delta.max()) if len(common) else 0.0,
    }


def separate_match_probabilities(comparisons):
    structure = deepcopy(comparisons)
    values = []
    for comparison in structure:
        for level in comparison["comparison_levels"]:
            if isinstance(level.get("m_probability"), (float, int)):
                values.append(level["m_probability"])
                level["m_probability"] = "<numeric>"
    return structure, values


def audit_arm(base, arm):
    _, _, expected = assignments(base)
    _, _, actual = assignments(arm)
    assert set(expected.index) == set(actual.index)
    changed = int(
        expected.fillna("").ne(actual.reindex(expected.index).fillna("")).sum()
    )
    ev = {
        "early_rejections": 0,
        "block_hits": 0,
        "score_hits": 0,
        "reference_candidates_reused": 0,
        "prediction_inputs_reused": 0,
    }
    mismatches = []
    decision_diffs = []
    model_diffs = []
    changed_match_probabilities = 0
    max_match_probability_delta = 0.0
    other_model_diffs = []
    models_compared = 0
    diagnostics = Counter()
    rejected_pairs = Counter()
    refs = chunks(base)
    trial = chunks(arm)
    assert refs and [p.name for p in refs] == [p.name for p in trial]
    for ref, case in zip(refs, trial, strict=True):
        a, b = ref / "matching", case / "matching"
        if (b / "events.json").exists():
            events = read(b / "events.json")
            rejected_pairs.update(events["early_rejections"].keys())
            for k in ("early_rejections", "block_hits", "score_hits"):
                ev[k] += len(events[k])
            ev["reference_candidates_reused"] += sum(events["block_hits"].values())
            ev["prediction_inputs_reused"] += sum(events["score_hits"].values())
        before, after = read(a / "score.json")["pairs"], read(b / "score.json")["pairs"]
        assert before.keys() == after.keys()
        models = sorted(path.name for path in (a / "models").glob("*.json"))
        assert models == sorted(path.name for path in (b / "models").glob("*.json"))
        for filename in models:
            original_model, other_model = (
                read(a / "models" / filename),
                read(b / "models" / filename),
            )
            models_compared += 1
            for field in ("comparisons", "probability_two_random_records_match"):
                if original_model[field] != other_model[field]:
                    model_diffs.append([case.name, filename, field])
                    if field == "comparisons":
                        structure, values = separate_match_probabilities(
                            original_model[field]
                        )
                        new_structure, new_values = separate_match_probabilities(
                            other_model[field]
                        )
                        if structure == new_structure:
                            for first, second in zip(values, new_values, strict=True):
                                changed_match_probabilities += int(first != second)
                                max_match_probability_delta = max(
                                    max_match_probability_delta, abs(first - second)
                                )
                            continue
                    other_model_diffs.append([case.name, filename, field])
        for pair, entry in before.items():
            for key in entry.keys() | after[pair].keys():
                if entry.get(key) != after[pair].get(key):
                    diagnostics[key] += 1
                    if key in {"mode", "borrowed_from", "training_pairs", "prior"}:
                        decision_diffs.append([case.name, pair, key])
        for file in ("candidates.parquet", "pairs.csv", "membership.csv"):
            if sha(a / file) != sha(b / file):
                finding = {"chunk": case.name, "file": file}
                if file == "pairs.csv":
                    finding.update(differences(a / file, b / file))
                mismatches.append(finding)
    final = {
        file: sha(arm / "merged" / file) for file in ("pairs.csv", "membership.csv")
    }
    parity = {file: h == sha(base / "merged" / file) for file, h in final.items()}
    final_diff = (
        {}
        if parity["pairs.csv"]
        else differences(base / "merged/pairs.csv", arm / "merged/pairs.csv")
    )
    return dict(
        **read(arm / "timing.json"),
        events=ev,
        rejected_pairs=dict(rejected_pairs),
        final_hashes=final,
        final_equal=parity,
        changed_dbpedia_assignments=changed,
        final_pair_differences=final_diff,
        chunk_mismatches=mismatches,
        model_decision_differences=decision_diffs,
        compared_effective_models=models_compared,
        effective_model_differences=model_diffs,
        changed_match_probabilities=changed_match_probabilities,
        max_abs_match_probability_delta=max_match_probability_delta,
        other_effective_model_differences=other_model_diffs,
        differing_score_report_fields=dict(diagnostics),
    )


if __name__ == "__main__":
    scratch = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    cli.U_SAMPLE_PAIRS, cli.SEED = 5_000_000, 1
    reports = {
        "configuration": {
            "matcher_commit": "dc81e0f22905b3e4c2881fab841e99f1a47e49c9",
            "madi_commit": "062058d09c8abd97026e6d4e9908b433753f58d3",
            "python": sys.version.split()[0],
            "packages": {
                name: version(name)
                for name in ["splink", "duckdb", "pandas", "uma-pydi"]
            },
            "chunk_rows": 2000,
            "u_sample_pairs": cli.U_SAMPLE_PAIRS,
            "seed": cli.SEED,
            "training_minimum": cli.DEFAULT_MIN_TRAINING_PAIRS,
            "score_cutoff": cli.DEFAULT_CUTOFF,
            "borrowed_link_cutoff": cli.DEFAULT_BORROWED_CUTOFF,
            "cpus": 4,
            "memory_gib": 10,
            "swap": False,
            "storage": "tmpfs",
            "workers": 1,
            "schema_sha256": sha(SCHEMA),
        }
    }
    for count in (10069, 20000):
        job = scratch / str(count)
        base = job / "baseline-1"
        traces = trace(job, base)
        assert traces["upload_rows"] == count
        cases = sorted({p.parent for p in job.glob("*/timing.json")})
        assert {p.name for p in cases} == {
            f"{arm}-{trial}"
            for arm in ("baseline", "early", "reuse", "both")
            for trial in (1, 2)
        }
        reports[count] = {
            "accuracy": traces,
            "borrowed_cutoff_sensitivity": cutoff_sensitivity(job, base),
            "runs": {p.name: audit_arm(base, p) for p in cases},
        }
        assert len({r["upload_sha256"] for r in reports[count]["runs"].values()}) == 1
    output.write_text(json.dumps(reports, indent=2) + "\n")
