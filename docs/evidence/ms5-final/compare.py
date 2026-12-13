"""The MS5 final comparison: every method on the same graded values, with intervals that resample whole companies.

Give each run folder with a label (the first one is the reference for the differences):

    containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test \\
        tuned=/repo/data/runs/<tuned test run> calibrated=/repo/data/runs/<calibrated test run> \\
        jev=/repo/data/runs/<jev test run> jev-ms4=/repo/data/runs/<jev --jev-raw test run> \\
        claude=/repo/data/runs/<llm-claude test run> --save

For each run it reads cells.csv (one row per graded value: fused value, confidence, correct), run.json (the threshold
its decisions used: on the test split, the one frozen on validation) and metrics.json (Jev or LLM cost and latency).
It prints a Markdown table, writes results.json next to this file, and with --save copies each run's cells.csv here
as <label>_cells.csv, so the numbers can be recomputed later from this folder alone (`--from-saved`).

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

from fusion_engine.agreement import error_upper_bound

HERE = Path(__file__).parent
KEY = ["anchor_id", "attribute"]
N_BOOT, SEED = 2000, 0


def load(label: str, folder: Path | None, split: str) -> dict:
    """One run: its graded values and the facts the table needs. folder None: the copy saved here (--from-saved)."""
    if folder is None:
        cells = pd.read_csv(HERE / f"{label}_cells.csv")
        info = json.loads((HERE / f"{label}_run.json").read_text())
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
    companies = Companies(runs[0]["cells"]["anchor_id"], n_boot=args.n_boot)
    results = {r["label"]: summarize(r, companies) for r in runs}
    diffs = {r["label"]: differences(runs[0], r, companies) for r in runs[1:]}
    out = {"split": args.split, "n_boot": args.n_boot, "seed": SEED, "results": results, "differences": diffs}
    if args.save and not args.from_saved:
        for r in runs:
            r["cells"].to_csv(HERE / f"{r['label']}_cells.csv", index=False)
            (HERE / f"{r['label']}_run.json").write_text(json.dumps(r["info"], indent=2))
    (HERE / f"results_{args.split}.json").write_text(json.dumps(out, indent=2))
    print(table(results, diffs))
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
