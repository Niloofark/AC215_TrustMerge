"""`tm-eval`: the team's grader. One JSON result per evaluation, written to data/eval/.

    tm-eval fusion   --run /data/runs/<run_id>          [--split validation|test --final]
    tm-eval matching --membership /data/matching/<name>/membership.csv [--split ...]

Rules: everything is tuned on validation; the test split needs --final, so it is run on purpose, once.
A fusion run is graded on the split it was fused on (from its run.json). Re-grading overwrites the earlier JSON.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from ._madi.fusion_score import SubmissionError, load_table
from .config import DEFAULT_BENCH, DEFAULT_OUT, MADI_COMMIT
from .fusion_eval import SplitMismatch, evaluate_run, gold_version, task_dir
from .matching_eval import MembershipError, evaluate_membership

# Problems with the input, shown as one line. Anything else (a bug) keeps its full traceback.
INPUT_ERRORS = (SplitMismatch, SubmissionError, MembershipError, OSError)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="tm-eval", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="what", required=True)
    for name, helptext in (("fusion", "score a fusion run folder"), ("matching", "score a membership.csv")):
        p = sub.add_parser(name, help=helptext)
        if name == "fusion":
            p.add_argument("--run", required=True, help="run folder with fused.csv (and membership.csv)")
        else:
            p.add_argument(
                "--membership", required=True, help="membership.csv: record_id, source, cluster_id"
            )
            p.add_argument(
                "--name",
                default=None,
                help="name for the result file (default: the membership's folder, e.g. v0_p1)",
            )
        p.add_argument("--split", choices=["validation", "test"], default="validation")
        p.add_argument(
            "--final", action="store_true", help="required for --split test (run the test set once)"
        )
        p.add_argument(
            "--bench", default=DEFAULT_BENCH, help="benchmark folder with the gold (pinned commit)"
        )
        p.add_argument("--out-root", default=DEFAULT_OUT, help="where the JSON result is written")
    args = ap.parse_args(argv)
    if getattr(args, "name", None) and (Path(args.name).name != args.name or args.name in (".", "..")):
        ap.error("--name is a file name, not a path (the result is always written inside --out-root)")
    if args.split == "test" and not args.final:
        ap.error("--split test needs --final: tune on validation; the test set is scored once, at the end.")
    return args


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> Path:
    args = parse_args(argv)
    try:
        if args.what == "fusion":
            source = Path(args.run)
            scores = evaluate_run(source, args.bench, args.split)
        else:
            source = Path(args.membership)
            scores = evaluate_membership(load_table(source), task_dir(args.bench), args.split)
    except INPUT_ERRORS as err:  # wrong split, missing or malformed input: a clear message, not a traceback
        if os.environ.get("TM_EVAL_DEBUG"):  # TM_EVAL_DEBUG=1 shows the full traceback instead
            raise
        raise SystemExit(f"tm-eval: {err}") from err
    if args.what == "fusion":
        name = source.name
        inputs = [source / "fused.csv", source / "membership.csv"]
    else:
        folder = source.parent.name
        name = "matching_" + (args.name or (folder if folder and folder != "matching" else source.stem))
        inputs = [source]
    result = {
        "evaluated": args.what,
        "name": name,
        "split": args.split,
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "evaluation_version": __version__,
        "madi_commit": MADI_COMMIT,
        "git_sha": os.environ.get("GIT_SHA") or "unknown",
        "inputs": {str(p): _sha256(p) for p in inputs if p.is_file()},
        "scores": scores,
    }
    if (
        args.what == "fusion"
    ):  # the fusion gold's version; the labelled matching pairs are not versioned this way
        result["fusion_gold_version"] = gold_version(args.bench)
    out_dir = Path(args.out_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}_{args.split}.json"
    out.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    if args.what == "fusion":
        print(
            f"{name} [{args.split}] fusion accuracy {scores['overall_accuracy_all_gold']:.4f} "
            f"on {scores.get('gold_cells_gradeable', '?')} graded values -> {out}"
        )
    else:
        o = scores["overall"]
        print(
            f"{name} [{args.split}] pair F1 {o['f1']:.4f} (precision {o['precision']:.4f}, "
            f"recall {o['recall']:.4f}) on {o['pairs']} labelled pairs -> {out}"
        )
    return out


def cli() -> None:
    """Console-script entry point (returns nothing, so the exit code is 0 on success)."""
    main()
