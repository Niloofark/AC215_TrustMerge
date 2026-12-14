"""The MS5 final comparison: every method on the same graded values, with intervals that resample whole companies.

Give each run folder with a label (the first one is the reference for the differences):

    containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test \\
        tuned=/repo/data/runs/<tuned test run> calibrated=/repo/data/runs/<calibrated test run> \\
        jev=/repo/data/runs/<jev test run> jev-ms4=/repo/data/runs/<jev --jev-raw test run> \\
        claude=/repo/data/runs/<llm-claude test run> --save

For each run it reads cells.csv (one row per graded value: fused value, confidence, correct), run.json (the threshold
its decisions used: on the test split, the one frozen on validation) and metrics.json (Jev or LLM cost and latency).
On the validation split, `calibrated=` may be the model folder instead of a run: its out-of-fold values
(oof_cells.csv) are the honest ones, and its frozen threshold is the one the test run uses.
It prints a Markdown table, writes results_<split>.json next to this file, and with --save copies each run's
cells.csv here as <label>_<split>_cells.csv, so the numbers can be recomputed later from this folder alone (`--from-saved`).

Two combinations of the runs, decided before any MS5 run (no new model calls; built from the runs' graded values):
- calibrated+jev: the calibrated model's value and confidence, but confidence 0 where Jev chose another value;
- vote: the tuned rules' value, with the lower of Jev's and Claude's confidence where the tuned rules, Jev and
  Claude all chose the same value, else 0.
"The same value" here is the same text of chosen_value, stricter than fusion's agreement rule (values_agree, which
also accepts, for example, key people in another order): the vote can only accept fewer values, never more.
Their 5% thresholds are chosen on validation (`--split validation` writes them to results_validation.json) and
applied unchanged on test.

The final method, decided before the runs (`choose`): on validation, the one that auto-accepts the most values with
the one-sided 95% error bound at or under 5%; a tie goes to the more accurate one; if none accepts anything, the
calibrated model (which then accepts nothing). The test split reports it, and every other method for comparison.

- Accuracy counts every graded value; values with no confidence count as wrong (as in fusion's metrics).
- AUC: how well the confidence ranks right values above wrong ones, on the values that have a confidence.
- Accepted: values at or above the run's threshold. The error bound is fusion's one-sided 95% Clopper-Pearson bound
  (`fusion_engine.agreement.error_upper_bound`), the measure of the 5% promise.
- Intervals: 95% percentile bootstrap over companies (anchor_id), N_BOOT samples, seed SEED; the differences use the
  same resampled companies for both runs (paired), like `bootstrap_by_cluster` in fusion.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from fusion_engine.agreement import accuracy_coverage_curve, error_upper_bound, threshold_for_tolerance

HERE = Path(__file__).parent
KEY = ["anchor_id", "attribute"]
N_BOOT, SEED = 2000, 0
TOLERANCE = 0.05
COMBINATIONS = {"calibrated+jev": ("calibrated", "jev"), "vote": ("tuned", "jev", "claude")}


def load(label: str, folder: Path | None, split: str) -> dict:
    """One run: its graded values and the facts the table needs. folder None: the copy saved here (--from-saved)."""
    if folder is None:
        cells = pd.read_csv(HERE / f"{label}_{split}_cells.csv")
        info = json.loads((HERE / f"{label}_{split}_run.json").read_text())
    elif (folder / "oof_cells.csv").is_file():  # a model folder: its out-of-fold values (validation only)
        oof = pd.read_csv(folder / "oof_cells.csv")
        metrics = json.loads((folder / "metrics.json").read_text())
        cells = oof.assign(confidence=oof["confidence_rules_pick"])
        info = {
            "run_id": metrics.get("model_version") or folder.name,
            "split": metrics.get("split"),
            "method": "calibrated (out-of-fold)",
            "threshold": metrics["frozen_threshold"]["threshold"],
            "tolerance": metrics["frozen_threshold"]["tolerance"],
            "jev": None,
        }
    else:
        cells = pd.read_csv(folder / "cells.csv")
        metrics = json.loads((folder / "metrics.json").read_text())
        run = json.loads((folder / "run.json").read_text())
        info = {
            "run_id": run.get("run_id") or metrics.get("run_id") or folder.name,
            "split": metrics.get("split"),
            "method": metrics.get("method"),
            "threshold": run.get("threshold"),
            "tolerance": run.get("tolerance"),
            "jev": metrics.get("jev"),
        }
    if info["split"] != split:
        raise SystemExit(f"{label}: run {info['run_id']} is on the {info['split']} split, not {split}")
    cells["correct"] = cells["correct"].astype(bool)
    return {"label": label, "cells": cells, "info": info}


def auc(confidence: np.ndarray, correct: np.ndarray) -> float:
    if correct.all() or not correct.any():
        return float("nan")
    return float(roc_auc_score(correct, confidence))


class Companies:
    """Bootstrap samples of companies, shared by every statistic so differences are paired."""

    def __init__(self, anchors: pd.Series, n_boot: int = N_BOOT, seed: int = SEED) -> None:
        self.names = sorted(anchors.unique())
        rng = np.random.default_rng(seed)
        self.samples = rng.integers(0, len(self.names), size=(n_boot, len(self.names)))

    def rows(self, anchors: pd.Series) -> list[np.ndarray]:
        """Per bootstrap sample, the row positions of `anchors` that belong to the sampled companies."""
        where = {name: np.flatnonzero(anchors.to_numpy() == name) for name in self.names}
        groups = [where[name] for name in self.names]
        return [np.concatenate([groups[i] for i in sample]) for sample in self.samples]

    @staticmethod
    def interval(values: list[float]) -> list[float]:
        v = np.array([x for x in values if not np.isnan(x)])
        return [round(float(np.percentile(v, 2.5)), 3), round(float(np.percentile(v, 97.5)), 3)]


def summarize(run: dict, companies: Companies) -> dict:
    cells, info = run["cells"], run["info"]
    correct = cells["correct"].to_numpy()
    conf = cells["confidence"].to_numpy(dtype=float)
    scored = ~np.isnan(conf)
    rows = companies.rows(cells["anchor_id"])
    threshold = info["threshold"]
    accepted = scored & (conf >= threshold) if threshold is not None else np.zeros(len(cells), bool)
    n_acc, n_wrong = int(accepted.sum()), int((accepted & ~correct).sum())
    jev = info.get("jev") or {}
    return {
        "run_id": info["run_id"],
        "values": len(cells),
        "scored": int(scored.sum()),
        "accuracy": round(float(correct.mean()), 3),
        "accuracy_95": companies.interval([float(correct[r].mean()) for r in rows]),
        "auc": round(auc(conf[scored], correct[scored]), 3),
        "auc_95": companies.interval([auc(conf[r][scored[r]], correct[r][scored[r]]) for r in rows]),
        "threshold": threshold,
        "tolerance": info.get("tolerance"),
        "accepted": n_acc,
        "wrong": n_wrong,
        "error_bound": round(error_upper_bound(n_wrong, n_acc), 4) if n_acc else None,
        "requests": jev.get("requests"),
        "cost_usd": jev.get("cost_usd"),
        "latency_p50_s": jev.get("latency_p50_s"),
        "model": jev.get("model"),
    }


def differences(ref: dict, other: dict, companies: Companies) -> dict:
    """other minus ref, on the values both graded, with paired company intervals."""
    a = ref["cells"][[*KEY, "confidence", "correct"]]
    b = other["cells"][[*KEY, "confidence", "correct"]]
    both = a.merge(b, on=KEY, suffixes=("_a", "_b"))
    rows = companies.rows(both["anchor_id"])
    ka, kb = both["correct_a"].to_numpy(), both["correct_b"].to_numpy()
    ca, cb = both["confidence_a"].to_numpy(dtype=float), both["confidence_b"].to_numpy(dtype=float)
    s = ~np.isnan(ca) & ~np.isnan(cb)

    def d_auc(r):
        m = s[r]
        return auc(cb[r][m], kb[r][m]) - auc(ca[r][m], ka[r][m])

    all_rows = np.arange(len(both))
    return {
        "accuracy": round(float(kb.mean() - ka.mean()), 3),
        "accuracy_95": companies.interval([float(kb[r].mean() - ka[r].mean()) for r in rows]),
        "auc": round(d_auc(all_rows), 3),
        "auc_95": companies.interval([d_auc(r) for r in rows]),
        "values": len(both),
    }


def combine(name: str, runs: dict[str, dict]) -> dict:
    """One of COMBINATIONS as a run of its own: its graded values and confidence."""
    parts = COMBINATIONS[name]
    first = runs[parts[0]]["cells"][[*KEY, "chosen_value", "confidence", "correct"]]
    both = first
    for label in parts[1:]:
        other = runs[label]["cells"][[*KEY, "chosen_value", "confidence"]]
        both = both.merge(other, on=KEY, suffixes=("", f"_{label}"))
    same = both["confidence"].notna()
    for label in parts[1:]:
        same &= both[f"confidence_{label}"].notna() & (both["chosen_value"] == both[f"chosen_value_{label}"])
    if name == "calibrated+jev":
        conf = both["confidence"]
    else:  # the lower of the two models' confidences
        conf = both[[f"confidence_{label}" for label in parts[1:]]].min(axis=1)
    cells = both[[*KEY, "chosen_value", "correct"]].assign(confidence=np.where(same, conf, 0.0))
    cells.loc[both["confidence"].isna(), "confidence"] = np.nan  # no value to accept either way
    info = {"run_id": "+".join(runs[p]["info"]["run_id"] for p in parts), "method": f"combination: {name}"}
    return {"label": name, "cells": cells, "info": info}


def validation_threshold(cells: pd.DataFrame) -> dict:
    """fusion's rule: the lowest threshold whose one-sided 95% upper bound on the accepted error is <= 5%."""
    curve = accuracy_coverage_curve(cells[["confidence", "correct"]].dropna(subset=["confidence"]))
    return threshold_for_tolerance(curve, TOLERANCE)


def choose(results: dict) -> str:
    """The final method: the most values accepted at 5% on validation, then the more accurate; else calibrated."""
    best = max(results, key=lambda label: (results[label]["accepted"], results[label]["accuracy"]))
    return best if results[best]["accepted"] > 0 else "calibrated"


def table(results: dict, diffs: dict) -> str:
    def iv(x):
        return f"[{x[0]:.3f}, {x[1]:.3f}]"

    lines = [
        "| Method | Accuracy [95%] | AUC [95%] | Threshold (from validation) | Accepted | Wrong | Error bound |"
        " Requests, cost |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for label, r in results.items():
        th = "none (accepts nothing)" if r["threshold"] is None else f"{r['threshold']:.3f}"
        bound = "" if r["error_bound"] is None else f"{r['error_bound']:.1%}"
        cost = "" if r["requests"] is None else f"{r['requests']}, US${r['cost_usd']:.4f}"
        lines.append(
            f"| {label} | {r['accuracy']:.3f} {iv(r['accuracy_95'])} | {r['auc']:.3f} {iv(r['auc_95'])} | {th} |"
            f" {r['accepted']} of {r['values']} | {r['wrong']} | {bound} | {cost} |"
        )
    ref = next(iter(results))
    lines += ["", f"| Difference from {ref} | Accuracy [95%] | AUC [95%] |", "|---|---|---|"]
    for label, d in diffs.items():
        lines.append(
            f"| {label} | {d['accuracy']:+.3f} {iv(d['accuracy_95'])} | {d['auc']:+.3f} {iv(d['auc_95'])} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="label=run folder (or just labels with --from-saved)")
    ap.add_argument("--split", choices=["validation", "test"], default="test")
    ap.add_argument(
        "--save", action="store_true", help="copy each run's cells.csv and facts into this folder"
    )
    ap.add_argument("--from-saved", action="store_true", help="recompute from the copies saved here")
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    args = ap.parse_args(argv)
    runs = []
    for item in args.runs:
        label, _, folder = item.partition("=")
        runs.append(load(label, None if args.from_saved else Path(folder), args.split))
    keys = [set(map(tuple, r["cells"][KEY].to_numpy())) for r in runs]
    if any(k != keys[0] for k in keys):
        raise SystemExit("the runs graded different values: compare runs of the same split and gold only")
    by_label = {r["label"]: r for r in runs}
    frozen = {}
    if args.split == "test":
        saved = HERE / "results_validation.json"
        if not saved.is_file():
            raise SystemExit(
                "run --split validation first: it freezes the combinations' thresholds and the choice"
            )
        frozen = json.loads(saved.read_text())
    for name, parts in COMBINATIONS.items():
        if all(p in by_label for p in parts):
            combo = combine(name, by_label)
            if args.split == "validation":
                combo["info"]["threshold"] = validation_threshold(combo["cells"])["threshold"]
            else:
                combo["info"]["threshold"] = frozen["frozen_thresholds"][name]
            runs.append(combo)
    if args.split == "validation":  # the runs' own 5% thresholds on these values, as fusion chooses them
        for r in runs[: len(by_label)]:
            if r["label"] != "calibrated":  # the model folder's threshold is already the frozen one
                r["info"]["threshold"] = validation_threshold(r["cells"])["threshold"]
    companies = Companies(runs[0]["cells"]["anchor_id"], n_boot=args.n_boot)
    results = {r["label"]: summarize(r, companies) for r in runs}
    diffs = {r["label"]: differences(runs[0], r, companies) for r in runs[1:]}
    out = {"split": args.split, "n_boot": args.n_boot, "seed": SEED, "results": results, "differences": diffs}
    if args.split == "validation":
        out["frozen_thresholds"] = {label: r["threshold"] for label, r in results.items()}
        out["choice"] = choose(results)
    else:
        out["choice"] = frozen["choice"]
        for label, r in results.items():  # every test threshold must be the one frozen on validation
            if label in frozen["frozen_thresholds"] and r["threshold"] != frozen["frozen_thresholds"][label]:
                print(
                    f"warning: {label}'s test threshold {r['threshold']} is not the validation one "
                    f"{frozen['frozen_thresholds'][label]}",
                    file=sys.stderr,
                )
    if args.save and not args.from_saved:
        for r in runs[: len(by_label)]:  # the combinations are recomputed from these
            r["cells"].to_csv(HERE / f"{r['label']}_{args.split}_cells.csv", index=False)
            (HERE / f"{r['label']}_{args.split}_run.json").write_text(json.dumps(r["info"], indent=2))
    (HERE / f"results_{args.split}.json").write_text(json.dumps(out, indent=2))
    print(table(results, diffs))
    print(f"\nFinal method (chosen on validation): {out['choice']}")
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
