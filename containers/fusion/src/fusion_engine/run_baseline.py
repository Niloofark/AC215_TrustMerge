"""Fusion CLI: build candidates, fuse with the naive or tuned rules, write fusion decisions, evaluate.

Examples (inside the container, data/ mounted at /data):
    # validation, gold clusters (isolates fusion from matching errors)
    python -m fusion_engine.run_baseline --method tuned --split validation --clusters gold
    # validation, pipeline clusters from matching/membership.csv
    python -m fusion_engine.run_baseline --method tuned --split validation --clusters pipeline
    # product use (no gold): reuse rules + threshold of a validation run
    python -m fusion_engine.run_baseline --method tuned --split none --clusters pipeline --from-run /data/runs/<run_id>
    # FINAL test evaluation (once, MS5): rules + thresholds frozen from a validation run
    python -m fusion_engine.run_baseline --method tuned --split test --clusters gold --from-run /data/runs/<run_id> --final
    # MS3 calibrated confidence: rules, model and thresholds from a model folder written by fusion-train
    python -m fusion_engine.run_baseline --method calibrated --model /data/runs/<run_id>/model --clusters pipeline
    # Jev picks among the source values and gives the confidence (needs OPENROUTER_API_KEY; tuned rules from --from-run)
    python -m fusion_engine.run_baseline --method jev --split none --clusters pipeline --from-run /data/runs/<run_id>
    # FINAL test evaluation of Jev (once, MS5): its threshold frozen from a Jev validation run
    python -m fusion_engine.run_baseline --method jev --split test --clusters pipeline --from-run /data/runs/<jev run> --final
    # a general LLM (Claude) answers the same questions (needs ANTHROPIC_API_KEY); --jev-raw: the MS4 behaviour
    python -m fusion_engine.run_baseline --method jev --llm claude --split validation --clusters pipeline --from-run ...

Writes data/runs/<run_id>/ in the API's run-folder format (containers/api/README.md):
fused.csv, candidates.csv, membership.csv, scores.json, run.json, plus fusion's own files
(fusion_decisions.jsonl, metrics.json, curve.csv, cells.csv, ...), which the API ignores.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from . import __version__
from ._madi.fusion_gold import anchors_by_cluster
from ._madi.fusion_score import score_fusion
from .agreement import (
    accuracy_coverage_curve,
    apply_threshold,
    bootstrap_ratio,
    error_upper_bound,
    threshold_for_tolerance,
    unanimous_share,
)
from .baseline import (
    fuse_all,
    fused_table,
    group_candidates,
    load_choices,
    naive_choices,
    save_choices,
    score_cells,
    tune_choices,
)
from .benchmark_adapter import (
    bench_gold_version,
    gold_cells,
    gold_membership,
    raw_tables,
    source_dates_from_metadata,
    task_dir,
)
from .calibrated import apply_scores, schema_checks, score_candidates
from .candidates import build_candidates, load_normalized, load_source_dates
from .claude_transport import CACHE_VERSION, DEFAULT_CLAUDE_MODEL, ClaudeTransport
from .config import (
    APP_THRESHOLD,
    ATTRIBUTES,
    DEFAULT_BENCH,
    DEFAULT_MATCHING,
    DEFAULT_NORMALIZED,
    DEFAULT_OUT_ROOT,
    DEFAULT_TOLERANCE,
    DOMAIN,
    MADI_COMMIT,
    N_BOOT,
    SEED,
    TOLERANCES,
)
from .decision import decide
from .error_analysis import breakdown, categorize
from .industry import MODES as INDUSTRY_MODES
from .industry import for_app, map_industry_candidates
from .jev_client import WORKERS, JevClient, JevError, JevKeyMissing, Transport
from .jev_fusion import apply_picks, clusters_fully_answered, score_with_jev
from .model import load as load_model
from .scoring import MadiScorer, lenient_match

log = logging.getLogger("fusion")

JEV_MAX_USD = 1.0  # spend cap of one fusion run


def sha256(path: Path) -> str | None:
    if not path or not Path(path).is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_sha() -> str | None:
    if os.environ.get("GIT_SHA"):
        return os.environ["GIT_SHA"]
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                cwd=Path(__file__).parent,
                timeout=5,
            ).stdout.strip()
            or None
        )
    except Exception:
        return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--method",
        choices=["naive", "tuned", "calibrated", "jev"],
        default="tuned",
        help="calibrated: tuned rules pick, the trained model gives the confidence (needs --model); "
        "jev: Jev picks among the source values and gives the confidence (needs --from-run for the rules)",
    )
    ap.add_argument("--model", default=None, help="model folder from fusion-train (for --method calibrated)")
    ap.add_argument("--split", choices=["validation", "test", "none"], default="validation")
    ap.add_argument("--clusters", choices=["gold", "pipeline"], default="gold")
    ap.add_argument("--bench", default=DEFAULT_BENCH, help="MaDI-Bench clone (pinned commit)")
    ap.add_argument("--normalized-dir", default=DEFAULT_NORMALIZED)
    ap.add_argument("--sources-json", default=None, help="default: <normalized-dir>/sources.json")
    ap.add_argument("--membership", default=f"{DEFAULT_MATCHING}/membership.csv")
    ap.add_argument("--pairs", default=f"{DEFAULT_MATCHING}/pairs.csv")
    ap.add_argument(
        "--from-run", default=None, help="validation run folder to reuse rules and thresholds from"
    )
    ap.add_argument("--final", action="store_true", help="required for --split test (run the test set once)")
    ap.add_argument(
        "--tolerance",
        type=float,
        choices=TOLERANCES,
        default=None,
        help="tolerance used for decisions (one of the tolerances thresholds are computed for); "
        f"default {DEFAULT_TOLERANCE}, or the model's tolerance for --method calibrated",
    )
    ap.add_argument("--out-root", default=DEFAULT_OUT_ROOT)
    ap.add_argument("--run-id", default=None)
    ap.add_argument(
        "--added-source",
        default=None,
        help="the source the upload pipeline added (recorded in run.json, with how matching paired it)",
    )
    ap.add_argument(
        "--started-from",
        choices=["app", "terminal"],
        default=None,
        help="where the upload run was started (needs --added-source; default terminal)",
    )
    ap.add_argument(
        "--jev-max-usd",
        type=float,
        default=None,
        help=f"--method jev: spend cap in USD (default {JEV_MAX_USD})",
    )
    ap.add_argument(
        "--jev-cache",
        default=None,
        help="--method jev: answer cache (default $TM_JEV_CACHE_DIR/fusion-cache.jsonl)",
    )
    ap.add_argument(
        "--jev-workers", type=int, default=None, help=f"--method jev: requests in flight (default {WORKERS})"
    )
    ap.add_argument(
        "--limit", type=int, default=None, help="--method jev: send at most this many new requests (a trial)"
    )
    ap.add_argument(
        "--jev-upload-only", action="store_true", help="score only companies containing an uploaded record"
    )
    ap.add_argument(
        "--llm",
        choices=["claude"],
        default=None,
        help="--method jev: a general LLM answers Jev's questions instead of Jev (needs ANTHROPIC_API_KEY; model "
        f"$TM_LLM_MODEL, default {DEFAULT_CLAUDE_MODEL})",
    )
    ap.add_argument(
        "--jev-raw",
        action="store_true",
        help="--method jev: the MS4 behaviour (picks every value, its probability is always the confidence), "
        "without the MS5 rules (JEV_PICK_ATTRIBUTES and the agreement rule); for comparison",
    )
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    ap.add_argument(
        "--industry-map",
        choices=INDUSTRY_MODES,
        default="flagged",
        help="how industry labels are mapped to GICS (see industry.py); 'none' for before/after comparisons",
    )
    ap.add_argument(
        "--no-industry-map",
        dest="industry_map",
        action="store_const",
        const="none",
        help="same as --industry-map none",
    )
    args = ap.parse_args(argv)
    calibrated = args.method == "calibrated"
    jev = args.method == "jev"
    for flag, value in (
        ("--jev-max-usd", args.jev_max_usd),
        ("--jev-cache", args.jev_cache),
        ("--jev-workers", args.jev_workers),
        ("--limit", args.limit),
        ("--llm", args.llm),
        ("--jev-raw", args.jev_raw or None),
    ):
        if value is not None and not jev:
            ap.error(f"{flag} is only used with --method jev")
    if args.llm and args.jev_upload_only:
        ap.error("--llm is for the comparison runs, not for uploads")
    if jev and not args.from_run:
        ap.error("--method jev needs --from-run <validation run> for the tuned rules")
    if args.jev_upload_only and not (jev and args.split == "none" and args.added_source):
        ap.error("--jev-upload-only needs --method jev, --split none and --added-source")
    if jev:
        args.jev_max_usd = JEV_MAX_USD if args.jev_max_usd is None else args.jev_max_usd
        args.jev_workers = WORKERS if args.jev_workers is None else args.jev_workers
        cache_name = f"llm-{args.llm}-{CACHE_VERSION}-cache.jsonl" if args.llm else "fusion-cache.jsonl"
        args.jev_cache = args.jev_cache or str(
            Path(os.environ.get("TM_JEV_CACHE_DIR", "/data/jev")) / cache_name
        )
    if calibrated and not args.model:
        ap.error("--method calibrated needs --model <folder written by fusion-train>")
    if args.model and not calibrated:
        ap.error("--model is only used with --method calibrated")
    if calibrated and args.from_run:
        ap.error("--method calibrated takes its rules and thresholds from --model, not --from-run")
    if args.split == "test" and calibrated and not args.final:
        ap.error("--split test needs --final: the test set is run once (team guide, section 7).")
    if args.split == "test" and not calibrated and not (args.final and args.from_run):
        ap.error(
            "--split test needs --final and --from-run <validation run>: tune and pick thresholds on "
            "validation only; the test set is run once (team guide, section 7)."
        )
    if args.split == "none" and not (args.from_run or calibrated):
        ap.error("--split none (no gold) needs --from-run <validation run> for rules and thresholds")
    if args.split == "none" and args.clusters == "gold":
        ap.error("gold clusters exist only for a gold split")
    if args.started_from and not args.added_source:
        ap.error("--started-from needs --added-source")
    if args.added_source and not args.started_from:
        args.started_from = "terminal"
    return args


MATCHING_FIELDS = ("mode", "borrowed_from", "cutoff", "prior", "training_pairs")


def _matching_pairs(membership_path: Path, source: str) -> dict[str, dict[str, object]]:
    """How matching paired the added source: its pairs' entries of metrics.json next to the membership file."""
    metrics_path = membership_path.parent / "metrics.json"
    if not metrics_path.is_file():
        return {}
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    pairs = {
        pair: {k: m.get(k) for k in MATCHING_FIELDS}
        for pair, m in sorted(metrics.items())
        if source in pair.split("__")
    }
    for pair, entry in pairs.items():
        entry.update({k: metrics[pair][k] for k in ("splink_mode", "splink_cutoff") if k in metrics[pair]})
        chunks = metrics[pair].get("chunks")
        if isinstance(chunks, list):  # a merged upload: how each chunk scored this pair
            entry["chunks"] = [{k: c.get(k) for k in ("chunk", "mode", "borrowed_from")} for c in chunks]
    return pairs


def _added_source_columns(normalized_dir: Path, source: str) -> list[dict[str, str]]:
    """The added source's columns and the attributes they were mapped to, from the schema mapping ingestion wrote
    next to the normalized sources (empty when there is none), so the app can show them."""
    path = normalized_dir / "schema_mapping.csv"
    if not path.is_file():
        return []
    mapping = pd.read_csv(path, dtype=str, keep_default_na=False)
    if not {"source_dataset", "source_column", "target_column"} <= set(mapping.columns):
        return []
    rows = mapping[mapping["source_dataset"] == source]
    return [{"name": r.source_column, "attribute": r.target_column} for r in rows.itertuples(index=False)]


def _borrowed_text(m: dict[str, object]) -> str | None:
    """What to say about a pair: 'links decided by Jev', or 'borrowed from <donor>' (also when only some chunks did)."""
    if m.get("mode") == "jev":  # Splink's own mode is under splink_mode and is not the one that linked
        return "links decided by Jev"
    chunks = m.get("chunks") if isinstance(m.get("chunks"), list) else []
    donors = sorted(
        {c["borrowed_from"] for c in chunks if c.get("mode") == "borrowed" and c.get("borrowed_from")}
    )
    if m.get("mode") == "borrowed":
        return "borrowed from " + (", ".join(donors) or str(m["borrowed_from"]))
    n = sum(c.get("mode") == "borrowed" for c in chunks)
    if m.get("mode") == "mixed" and n:
        return f"borrowed from {', '.join(donors) or 'another pair'} in {n} of {len(chunks)} chunks"
    return None


def _added_source_text(source: str, started_from: str, pairs: dict[str, dict[str, object]]) -> str:
    """One more sentence for run.json's description, e.g. 'Adds the source acme (from the app); ...'."""
    where = "from the app" if started_from == "app" else "from the terminal"
    borrowed = [f"{pair}: {text}" for pair, m in pairs.items() if (text := _borrowed_text(m))]
    return f"Adds the source {source} ({where})" + ("; " + ", ".join(borrowed) if borrowed else "") + "."


def run_label(method: str, clusters: str, membership: str, created: datetime) -> str:
    """The run's name in the app's run list, so runs can be told apart without opening them:
    e.g. "Fusion tuned · gold clusters · 19 Oct 16:54 UTC" or "Fusion tuned · v0_p1 clusters · ..."."""
    folder = Path(membership).parent.name
    source = "gold" if clusters == "gold" else (folder if folder and folder != "matching" else "matching")
    return f"Fusion {method} · {source} clusters · {created:%d %b %H:%M} UTC"


def new_run_dir(root: Path, base: str) -> Path:
    """Create root/base, or root/base-2, base-3, ... when that folder exists (two runs in the same minute)."""
    root.mkdir(parents=True, exist_ok=True)
    name, n = base, 2
    while True:
        try:
            (root / name).mkdir()
            return root / name
        except FileExistsError:
            name, n = f"{base}-{n}", n + 1


def main(argv: list[str] | None = None, *, jev_transport: Transport | None = None) -> Path:
    args = parse_args(argv)
    if args.run_id:
        out = Path(args.out_root) / args.run_id
        try:
            out.mkdir(parents=True)
        except FileExistsError:
            raise SystemExit(f"run folder {out} already exists; choose another --run-id") from None
    else:
        kind = f"llm-{args.llm}" if args.llm else args.method
        base = f"{datetime.now(UTC):%Y%m%d-%H%M}_{kind}_{args.split}_{args.clusters}"
        out = new_run_dir(Path(args.out_root), base)
    run_id = out.name
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(out / "run.log"), logging.StreamHandler()],
        force=True,
    )
    log.info("fusion-engine %s | run_id=%s", __version__, run_id)
    scorer = MadiScorer()
    has_gold = args.split != "none"
    model, model_meta = load_model(args.model) if args.method == "calibrated" else (None, {})
    if args.tolerance is None:
        args.tolerance = model_meta.get("tolerance", DEFAULT_TOLERANCE)
    if model is not None:
        log.info(
            "calibrated model %s (trained on %s)",
            model_meta.get("model_version"),
            model_meta.get("trained_on"),
        )

    # ---- inputs
    if args.clusters == "gold":
        membership = gold_membership(args.bench, args.split)
        membership_path = None
    else:
        membership_path = Path(args.membership)
        membership = pd.read_csv(membership_path, dtype=str)
    normalized = load_normalized(args.normalized_dir)
    sources_json = Path(args.sources_json or Path(args.normalized_dir) / "sources.json")
    source_dates = load_source_dates(sources_json) or source_dates_from_metadata(args.bench)
    pairs_path = Path(args.pairs)
    pairs = (
        pd.read_csv(pairs_path, dtype={"record_id_l": str, "record_id_r": str})
        if args.clusters == "pipeline" and pairs_path.is_file()
        else None
    )
    log.info(
        "membership: %d records in %d clusters (%s) | normalized: %d records | pairs: %s",
        len(membership),
        membership["cluster_id"].nunique(),
        args.clusters,
        len(normalized),
        "none" if pairs is None else len(pairs),
    )

    cands = build_candidates(membership, normalized, source_dates, pairs)
    taxonomy = _taxonomy_path(args.bench)
    cands = map_industry_candidates(cands, taxonomy, args.industry_map)
    changed = int((cands["value"] != cands["raw_value"]).sum())
    log.info(
        "industry mapped to GICS (%s): %d candidate values changed, %d ambiguous (taxonomy: %s)",
        args.industry_map,
        changed,
        int((cands["industry_mapping"] == "ambiguous").sum()),
        taxonomy or "none",
    )
    if model is not None:  # the `score` column: P(candidate is correct), read by the API
        cands["score"] = score_candidates(cands, membership, model, schema_checks(args.bench))
    groups = group_candidates(cands)
    log.info("candidates: %d rows, %d (cluster, attribute) groups", len(cands), len(groups))

    # ---- gold
    gold = gold_cells(args.bench, args.split) if has_gold else None
    anchor_to_cluster = {}
    if has_gold:
        anchors = anchors_by_cluster(membership, DOMAIN)
        anchor_to_cluster = {str(a): str(c) for c, a in anchors.items()}
        log.info(
            "gold (%s, %s): %d graded cells in %d records; %d records have a cluster",
            args.split,
            gold.attrs.get("gold_version"),
            len(gold),
            gold["anchor_id"].nunique(),
            sum(a in anchor_to_cluster for a in gold["anchor_id"].unique()),
        )

    # ---- rules
    prior_metrics = {}
    if args.from_run:
        prior = Path(args.from_run)
        prior_metrics = json.loads((prior / "metrics.json").read_text(encoding="utf-8"))
        # for jev only the rules are read, so any validation run with tuned_rules.json will do
        allowed = ("tuned", "calibrated", "jev") if args.method == "jev" else (args.method,)
        if prior_metrics.get("split") != "validation" or prior_metrics.get("method") not in allowed:
            names = ", ".join(allowed[:-1]) + " or " + allowed[-1] if len(allowed) > 1 else allowed[0]
            raise SystemExit(f"--from-run must be a validation run of method {names}")
        if args.method == "jev" and args.split == "test" and prior_metrics.get("method") != "jev":
            raise SystemExit("--split test with --method jev needs --from-run <a Jev validation run>")
    if args.method == "naive":
        choices = naive_choices()
    elif args.method == "calibrated":
        choices, _ = load_choices(Path(args.model) / "tuned_rules.json")
        log.info("tuned rules from the model folder %s", args.model)
    elif args.from_run:
        choices, _ = load_choices(Path(args.from_run) / "tuned_rules.json")
        log.info("tuned rules reused from %s", args.from_run)
    else:
        choices, trials = tune_choices(gold, anchor_to_cluster, groups, scorer, run_id)
        trials.to_csv(out / "rule_trials.csv", index=False)
        save_choices(
            choices,
            out / "tuned_rules.json",
            {"tuned_on": f"{args.split}/{args.clusters}", "run_id": run_id, "madi_commit": MADI_COMMIT},
        )
    if args.method in ("tuned", "calibrated", "jev") and not (out / "tuned_rules.json").exists():
        save_choices(
            choices, out / "tuned_rules.json", {"reused_from": args.from_run or args.model, "run_id": run_id}
        )
    log.info("rules: %s", {a: c.label for a, c in choices.items()})

    # ---- fuse
    decisions = fuse_all(groups, choices, run_id)
    jev_info = None
    if model is not None:
        apply_scores(decisions, cands, model_meta.get("model_version", "calibrated"))
    elif args.method == "jev":
        graded_anchors = set(gold["anchor_id"]) if gold is not None else set()
        graded = sorted(
            {cluster for anchor, cluster in anchor_to_cluster.items() if anchor in graded_anchors}
        )
        upload_clusters = None
        if args.jev_upload_only:
            upload_clusters = set(
                membership.loc[membership["source"] == args.added_source, "cluster_id"].astype(str)
            )
            order = sorted(upload_clusters)
        else:
            order = graded + sorted(set(membership["cluster_id"].astype(str)) - set(graded))
        try:
            client = _answer_client(args, jev_transport)
            # the test split's threshold must come from a validation run of the same model and rules
            if args.split == "test":
                prior_jev = prior_metrics.get("jev") or {}
                if (
                    prior_jev.get("model") != client.expected_model
                    or "raw" not in prior_jev  # written before MS5: its thresholds used the MS4 confidence
                    or bool(prior_jev["raw"]) != args.jev_raw
                ):
                    raise SystemExit(
                        "--split test needs --from-run <a validation run of the same model, with the same --jev-raw>"
                    )
            result = score_with_jev(cands, choices, client, order, args.limit, args.jev_workers)
        except JevError:
            shutil.rmtree(out, ignore_errors=True)  # leave no half-written run behind
            raise
        cands["score"] = result.scores
        apply_picks(
            decisions,
            cands,
            result,
            client.expected_model,
            upload_clusters=upload_clusters,
            label_prefix="llm" if args.llm else "jev",
            ms5_rules=not args.jev_raw,
        )
        jev_info = {**client.summary(result.answers), "limit": args.limit, "clusters_sent": len(result.sent)}
        jev_info.update(llm=args.llm, raw=args.jev_raw)
        if upload_clusters is not None:
            jev_info.update(scope="upload", upload_clusters=len(upload_clusters))
        if has_gold:  # some graded companies may get no Jev pick (--limit, or answers we cannot use)
            jev_info.update(
                graded_clusters=len(graded),
                graded_clusters_sent=len(set(graded) & result.sent),
                graded_clusters_answered=len(set(graded) & clusters_fully_answered(decisions, result)),
            )
        log.info("jev: %s", jev_info)
    for_app(cands).to_csv(out / "candidates.csv", index=False)
    membership[["record_id", "source", "cluster_id"]].to_csv(out / "membership.csv", index=False)
    fused = fused_table(decisions, sorted(membership["cluster_id"].astype(str).unique()))
    fused.to_csv(out / "fused.csv", index=False)

    metrics: dict = {
        "run_id": run_id,
        "method": args.method,
        "split": args.split,
        "clusters": args.clusters,
        "rules": {a: c.label for a, c in choices.items()},
    }
    if model is not None:
        metrics["calibrated"] = {
            "model": str(args.model),
            "model_version": model_meta.get("model_version"),
            "thresholds": model_meta.get("thresholds"),
            "in_sample": args.split == "validation",
            "note": (
                "The model was trained on the validation companies, so accuracy, curve and thresholds of this "
                "validation run are in-sample. Out-of-fold numbers are in the model folder's "
                "metrics.json. Decisions use the thresholds frozen in the model folder."
            ),
        }

    if jev_info:
        metrics["jev"] = jev_info

    # ---- evaluation (gold splits only)
    threshold = None
    if has_gold:
        cells = score_cells(gold, anchor_to_cluster, groups, decisions, scorer)
        cells["gold_in_gold_cluster"] = _gold_in_gold_cluster(
            args, gold, normalized, source_dates, scorer, cells
        )
        cells["gold_in_raw"] = _gold_in_raw(args, gold).to_numpy()
        cells["error_category"] = categorize(cells, args.clusters)
        overall, per_attr = breakdown(cells)
        per_attr.to_csv(out / "errors_by_attribute.csv")

        curve = accuracy_coverage_curve(cells)
        curve.to_csv(out / "curve.csv", index=False)
        ones = pd.Series(1.0, index=cells.index)
        acc_ci = bootstrap_ratio(cells, cells["correct"], ones, n_boot=args.n_boot)
        thresholds = {
            "ucb": [threshold_for_tolerance(curve, t, "ucb") for t in TOLERANCES],
            "point": [threshold_for_tolerance(curve, t, "point") for t in TOLERANCES],
        }
        if args.split == "validation":
            for t in thresholds["ucb"]:  # record-level CIs of coverage and accepted error at each threshold
                if t["threshold"] is not None:
                    acc = cells["confidence"].fillna(-1) >= t["threshold"]
                    t["coverage_ci95"] = bootstrap_ratio(cells, acc, ones, n_boot=args.n_boot)
                    t["error_ci95"] = bootstrap_ratio(cells, acc & ~cells["correct"], acc, n_boot=args.n_boot)
        # the benchmark's own scorer on our fused.csv + membership (what tm-eval reports)
        official = score_fusion(task_dir(args.bench), fused, membership, split=args.split)
        metrics.update(
            {
                "official": {
                    k: official[k]
                    for k in (
                        "overall_accuracy_all_gold",
                        "overall_accuracy_evaluated",
                        "gold_coverage",
                        "attribute_cell_coverage",
                        "gold_cells_total",
                        "gold_cells_gradeable",
                        "n_gold",
                        "n_gold_evaluated",
                        "per_attribute_accuracy_all_gold",
                    )
                },
                "accuracy_cells": float(cells["correct"].mean()),
                "accuracy_cells_ci95": acc_ci,
                "per_attribute": cells.groupby("attribute")["correct"]
                .mean()
                .reindex([a for a in ATTRIBUTES if a in set(cells["attribute"])])
                .round(4)
                .to_dict(),
                "n_cells": len(cells),
                "n_records": int(cells["anchor_id"].nunique()),
                "oracle_ceiling": float(cells["gold_in_candidates"].mean()),
                "unanimous": unanimous_share(cells),
                "thresholds": thresholds,
                "error_breakdown": overall,
            }
        )
        # what the app does at its default threshold, on the graded cells
        at_app = apply_threshold(cells.fillna({"confidence": -1}), APP_THRESHOLD)
        n_acc = at_app["accepted"]
        n_err = int(round((at_app["error_rate"] or 0) * n_acc))  # noqa: RUF046 (the product may be a NumPy float)
        at_app.update(
            {
                "threshold": APP_THRESHOLD,
                "errors": n_err,
                "error_ucb": error_upper_bound(n_err, n_acc) if n_acc else None,
            }
        )
        metrics["at_app_threshold"] = at_app
        if model is not None:  # frozen on validation by fusion-train, for every split
            threshold = _model_threshold(model_meta, args.tolerance)
            if args.split == "test":
                metrics["test_at_validation_threshold"] = apply_threshold(
                    cells.fillna({"confidence": -1}), threshold
                )
        elif args.method == "jev" and args.split == "validation":
            # the app accepts no Jev value; a Jev test run uses this run's validation thresholds
            threshold = None
        elif args.split == "validation":
            threshold = next(t for t in thresholds["ucb"] if t["tolerance"] == args.tolerance)["threshold"]
        else:  # test: thresholds frozen from validation
            threshold = _prior_threshold(prior_metrics, args.tolerance)
            metrics["test_at_validation_threshold"] = apply_threshold(
                cells.fillna({"confidence": -1}), threshold
            )
        cells["decision"] = [
            decide(c, v, threshold) for c, v in zip(cells["confidence"], cells["chosen_value"], strict=False)
        ]
        cells.to_csv(out / "cells.csv", index=False)
        log.info(
            "accuracy (cells) %.4f | official all-gold %.4f | oracle ceiling %.4f",
            metrics["accuracy_cells"],
            official["overall_accuracy_all_gold"],
            metrics["oracle_ceiling"],
        )
        log.info("at %.2f (the MS2 app default): %s", APP_THRESHOLD, metrics["at_app_threshold"])
        log.info(
            "auto-accept at %.0f%% (UCB): %s",
            100 * args.tolerance,
            next(t for t in thresholds["ucb"] if t["tolerance"] == args.tolerance),
        )
    else:
        if model is not None:
            threshold = _model_threshold(model_meta, args.tolerance)
        elif args.method == "jev":
            threshold = None
        else:
            threshold = _prior_threshold(prior_metrics, args.tolerance)

    # ---- fusion decisions
    counts = {"accept": 0, "review": 0, "unresolved": 0}
    with open(out / "fusion_decisions.jsonl", "w", encoding="utf-8") as f:
        for d in decisions.values():
            d.tolerance, d.threshold = args.tolerance, threshold
            d.decision = decide(d.confidence, d.chosen_value, threshold)
            counts[d.decision] += 1
            f.write(d.to_json() + "\n")
    metrics["decision_counts"] = counts
    # the app's split over every value (clusters x 8 attributes) at its default for this run: run.json's threshold,
    # and 1.0 (accept nothing, like the decisions) when no threshold meets the tolerance
    app_threshold = ACCEPT_NOTHING if threshold is None else threshold
    n_values = fused["_id"].nunique() * len(ATTRIBUTES)
    app_accept = sum(
        1 for d in decisions.values() if d.chosen_value is not None and (d.confidence or 0) >= app_threshold
    )
    app_review = sum(1 for d in decisions.values() if d.chosen_value is not None) - app_accept
    metrics["app_view"] = {
        "threshold": app_threshold,
        "values": n_values,
        "auto_accepted": app_accept,
        "needs_review": app_review,
        "unresolved": n_values - app_accept - app_review,
    }
    metrics["decision_threshold"] = {"tolerance": args.tolerance, "threshold": threshold}
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    if has_gold:  # the API shows these benchmark scores; same JSON as madi-score-fusion, keyed by split
        (out / "scores.json").write_text(
            json.dumps({args.split: official}, indent=2, default=str), encoding="utf-8"
        )
    created = datetime.now(UTC)
    run_info = {
        "run_id": run_id,
        "method": run_label(args.method, args.clusters, args.membership, created),
        "description": f"{_METHOD_TEXT[f'llm-{args.llm}' if args.llm else args.method]} on {args.clusters} clusters,"
        f" {args.split} split.",
        "created_at": created.isoformat(timespec="seconds"),
        "split": args.split,
        "clusters": args.clusters,
        "industry_map": args.industry_map,
        "rules": {a: c.label for a, c in choices.items()},
        # The threshold the decisions in fusion_decisions.jsonl used (null when no threshold meets the
        # tolerance, so nothing was auto-accepted). The API uses it as this run's default auto-accept threshold.
        "threshold": threshold,
        "tolerance": args.tolerance,
        "fusion_engine": __version__,
        "madi_commit": MADI_COMMIT,
    }
    if model is not None:
        run_info["model_version"] = model_meta.get("model_version")
    if jev_info:
        run_info["model_version"] = jev_info["model"]
        run_info["jev"] = jev_info
        if args.jev_upload_only:
            run_info["description"] += (
                " Jev scored companies from the upload. Other companies use tuned rules."
            )
        if jev_info.get("graded_clusters_answered", 0) < jev_info.get("graded_clusters", 0):
            run_info["description"] += (
                f" Only {jev_info['graded_clusters_answered']} of {jev_info['graded_clusters']} graded companies got a"
                " Jev pick for every value, so the accuracy figures mix Jev picks and tuned picks."
            )
    if args.added_source:
        run_info.update(
            added_source=args.added_source,
            started_from=args.started_from,
            matching_pairs=_matching_pairs(Path(membership_path), args.added_source)
            if membership_path
            else {},
            added_source_columns=_added_source_columns(Path(args.normalized_dir), args.added_source),
        )
        run_info["description"] += " " + _added_source_text(
            args.added_source, args.started_from, run_info["matching_pairs"]
        )
    (out / "run.json").write_text(json.dumps(run_info, indent=2), encoding="utf-8")

    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "container": "fusion",
        "code_version": __version__,
        "git_sha": git_sha(),
        "madi_commit": MADI_COMMIT,
        "gold_version": bench_gold_version(args.bench) if has_gold else None,
        "split": args.split,
        "method": args.method,
        "clusters": args.clusters,
        "python": platform.python_version(),
        "inputs": {
            str(p): sha256(Path(p))
            for p in [
                *sorted(Path(args.normalized_dir).glob("*.csv")),
                sources_json,
                membership_path,
                pairs_path if pairs is not None else None,
            ]
            if p is not None
        },
        "params": {
            "tolerance": args.tolerance,
            "n_boot": args.n_boot,
            "seed": SEED,
            "from_run": args.from_run,
            "industry_map": args.industry_map,
            "model": args.model,
            "model_version": model_meta.get("model_version"),
        },
    }
    if jev_info:
        manifest["params"].update(
            jev_model=client.model,
            jev_max_usd=args.jev_max_usd,
            limit=args.limit,
            jev_cache_sha256=sha256(Path(args.jev_cache)),
        )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log.info("app view: %s", metrics["app_view"])
    log.info("decisions: %s | artifacts written to %s", counts, out)
    return out


def _taxonomy_path(bench) -> Path | None:
    """GICS taxonomy file inside the benchmark folder, if present."""
    try:
        p = task_dir(bench) / "input" / "schemamatching" / "GICS_Industry_Taxonomy.csv"
    except FileNotFoundError:
        return None
    return p if p.is_file() else None


_METHOD_TEXT = {
    "naive": "Naive rules (prefer Forbes, then DBpedia, then FullContact)",
    "tuned": "Tuned rules (best rule per attribute on validation)",
    "calibrated": "Tuned rules with calibrated confidence (MS3 model)",
    "jev": "Jev (TypeSafe decision model) picks among the sources' values and gives the confidence",
    "llm-claude": "A general LLM (Claude) answers Jev's questions: it picks among the sources' values and states a "
    "confidence",
}


def _answer_client(args: argparse.Namespace, transport: Transport | None) -> JevClient:
    """The client that answers the questions: Jev, or with --llm a general LLM behind the same client."""
    if not args.llm:
        return JevClient(args.jev_cache, max_usd=args.jev_max_usd, transport=transport)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise JevKeyMissing("ANTHROPIC_API_KEY is not set")
    model = os.environ.get("TM_LLM_MODEL") or DEFAULT_CLAUDE_MODEL
    return JevClient(
        args.jev_cache,
        model=model,
        expected_model=model,
        max_usd=args.jev_max_usd,
        api_key=key,
        transport=ClaudeTransport(transport),
    )


# The API's default for a run whose run.json has "threshold": null (containers/api, runs.ACCEPT_NOTHING).
ACCEPT_NOTHING = 1.0


def _model_threshold(meta: dict, tolerance: float) -> float | None:
    return (meta.get("thresholds") or {}).get(str(tolerance))


def _prior_threshold(prior_metrics: dict, tolerance: float) -> float | None:
    for t in prior_metrics.get("thresholds", {}).get("ucb", []):
        if t["tolerance"] == tolerance:
            return t["threshold"]
    return None


def _gold_in_gold_cluster(args, gold, normalized, source_dates, scorer, cells) -> pd.Series:
    """Is the correct value among the normalized candidates of the GOLD cluster?"""
    if args.clusters == "gold":
        return cells["gold_in_candidates"]
    gm = gold_membership(args.bench, args.split)
    gold_cands = map_industry_candidates(
        build_candidates(gm, normalized, source_dates), _taxonomy_path(args.bench), args.industry_map
    )
    groups = group_candidates(gold_cands)
    return pd.Series(
        [
            any(
                scorer.is_correct(g.attribute, c.value, g.gold_value)
                for c in groups.get((str(g.gold_id), g.attribute), [])
            )
            for g in gold.itertuples(index=False)
        ],
        index=cells.index,
    )


def _gold_in_raw(args, gold) -> pd.Series:
    """Does any RAW (un-normalized) value of the gold cluster's records match the gold value leniently?"""
    gm = gold_membership(args.bench, args.split)
    raw = raw_tables(args.bench)
    groups = group_candidates(build_candidates(gm, raw))
    return pd.Series(
        [
            any(
                lenient_match(g.attribute, c.value, g.gold_value)
                for c in groups.get((str(g.gold_id), g.attribute), [])
            )
            for g in gold.itertuples(index=False)
        ]
    )


def cli(argv: list[str] | None = None, *, jev_transport: Transport | None = None) -> None:
    """Console entry point (`fusion-run`): exit 0 on success; a Jev stop exits 3, 4 or 5 with the reason on stderr."""
    try:
        main(argv, jev_transport=jev_transport)
    except JevError as exc:
        print(f"jev: {exc}", file=sys.stderr)
        raise SystemExit(exc.exit_code) from None


if __name__ == "__main__":
    cli()
