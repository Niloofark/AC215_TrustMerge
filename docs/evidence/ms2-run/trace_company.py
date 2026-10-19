"""Trace one company through a fusion run: raw rows, normalized rows, gold cluster, candidates,
fusion decisions, and what the API returns. Prints Markdown.

Run from the repository root while `just run` has the API up on :9000, for example:

    uv run --project containers/fusion python docs/evidence/ms2-run/trace_company.py \
        --run-id 20261019-1742_tuned_validation_gold \
        --cluster http://www.forbes.com/companies/qualcomm/ > docs/evidence/ms2-run/trace-qualcomm.md

It uses the fusion package's own benchmark loader, so the gold cluster and gold values are the ones
the run was scored against.
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd
from fusion_engine.benchmark_adapter import gold_cells, gold_membership, task_dir
from fusion_engine.config import ATTRIBUTES, SOURCES


def md_table(df: pd.DataFrame) -> str:
    """A GitHub Markdown table; cells are stringified, `|` escaped and newlines flattened."""

    def cell(value: object) -> str:
        text = "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value)
        return text.replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(map(str, df.columns)) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def get_json(url: str) -> Any:
    """Decoded JSON body of a GET request."""
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)


def raw_rows(bench: Path, members: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """Raw MaDI-Bench rows of the cluster's records, with the source's own column names.

    In all three Companies source tables the first column is the record id.
    """
    out: list[tuple[str, pd.DataFrame]] = []
    for source in SOURCES:
        ids = set(members.loc[members["source"] == source, "record_id"])
        if not ids:
            continue
        table = pd.read_csv(task_dir(bench) / "input" / "data" / f"{source}.csv", dtype=str, keep_default_na=False)
        out.append((source, table[table.iloc[:, 0].isin(ids)]))
    return out


def normalized_rows(normalized: Path, members: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """Normalized rows of the cluster's records from `data/normalized/<source>.csv`."""
    out: list[tuple[str, pd.DataFrame]] = []
    for source in SOURCES:
        ids = set(members.loc[members["source"] == source, "record_id"])
        if not ids:
            continue
        table = pd.read_csv(normalized / f"{source}.csv", dtype=str, keep_default_na=False)
        out.append((source, table[table["record_id"].isin(ids)]))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--cluster", required=True, help="cluster id (the gold <id>, a Forbes URL for most companies)")
    ap.add_argument("--data", default="data", help="the repository's data/ folder")
    ap.add_argument("--api", default="http://localhost:9000")
    args = ap.parse_args(argv)

    data = Path(args.data)
    bench, run = data / "raw" / "madi", data / "runs" / args.run_id
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    split, clusters = manifest["split"], manifest["clusters"]
    members = gold_membership(bench, split)
    members = members[members["cluster_id"] == args.cluster]
    if members.empty:
        raise SystemExit(f"{args.cluster} is not a gold cluster of the {split} split")
    gold = gold_cells(bench, split)
    gold = gold[gold["gold_id"] == args.cluster].set_index("attribute")["gold_value"]
    cands = pd.read_csv(run / "candidates.csv", dtype=str, keep_default_na=False)
    cands = cands[cands["cluster_id"] == args.cluster]
    with open(run / "fusion_decisions.jsonl", encoding="utf-8") as f:
        decisions = [d for d in map(json.loads, f) if d["cluster_id"] == args.cluster]
    if not decisions:
        raise SystemExit(f"run {args.run_id} has no fusion decisions for {args.cluster} (no candidate values)")
    cells = pd.read_csv(run / "cells.csv", dtype={"cluster_id": str})
    correct = cells[cells["cluster_id"] == args.cluster].set_index("attribute")["correct"]

    name = next((d["chosen_value"] for d in decisions if d["attribute"] == "name"), args.cluster)
    api_run = urllib.parse.quote(args.run_id, safe="")
    query = {"status": "all", "q": name, "sort": "entity", "limit": 500}
    page = get_json(f"{args.api}/api/runs/{api_run}/cells?" + urllib.parse.urlencode(query))
    api_cells = [c for c in page["items"] if c["cluster_id"] == args.cluster]
    city = next((c for c in api_cells if c["attribute"] == "city"), None)
    detail = get_json(f"{args.api}/api/runs/{api_run}/cells/{city['cell_id']}") if city else None

    print(f"# Trace: {name}\n")
    print(f"Run `{args.run_id}` ({manifest['method']} rules, {split} split, {clusters} clusters). "
          f"Cluster `{args.cluster}`. Generated by [trace_company.py](trace_company.py).\n")
    if clusters == "gold":
        print("The clusters are the benchmark's gold clusters, an oracle stand-in for matching, which is not "
              "built yet. Matching errors are therefore absent from this trace.\n")

    print("## 1. Raw source rows\n")
    print("MaDI-Bench inputs in `data/raw/madi/use cases/companies/base/input/data/`, with each source's own "
          "column names.\n")
    for source, rows in raw_rows(bench, members):
        print(f"**{source}.csv**\n\n{md_table(rows)}\n")

    print("## 2. Normalized rows (ingestion)\n")
    print("`data/normalized/<source>.csv`: columns mapped to the target schema and values normalized.\n")
    for source, rows in normalized_rows(data / "normalized", members):
        print(f"**{source}.csv**\n\n{md_table(rows)}\n")

    print("## 3. Gold cluster and gold values\n")
    print(f"Members of the gold entity in the {split} gold (`fusion_engine.benchmark_adapter.gold_membership`):\n")
    print(md_table(members[["record_id", "source", "cluster_id"]]) + "\n")
    print("Gold values the run is scored against (`gold_cells`; an attribute without a gold value is not "
          "graded):\n")
    print(md_table(pd.DataFrame({"attribute": [a for a in ATTRIBUTES if a in gold.index],
                                 "gold_value": [gold[a] for a in ATTRIBUTES if a in gold.index]})) + "\n")

    print("## 4. Candidate values (`candidates.csv`)\n")
    print(md_table(cands[["attribute", "source", "record_id", "value", "source_date"]]) + "\n")

    print("## 5. Fused value, confidence and decision (`fusion_decisions.jsonl`)\n")
    threshold = decisions[0]["threshold"]
    print(f"The run's threshold at tolerance {decisions[0]['tolerance']} is `{json.dumps(threshold)}`"
          + (": no confidence level kept the error of accepted values within the tolerance, so every value "
             "goes to review." if threshold is None else ".")
          + " `correct` comes from `cells.csv` (the benchmark comparator against the gold value).\n")
    rows = pd.DataFrame([{"attribute": d["attribute"], "fused_value": d["chosen_value"], "rule": d["method"],
                          "confidence": d["confidence"], "supporting_sources": ", ".join(d["supporting_sources"]),
                          "decision": d["decision"], "reason": d["reason"],
                          "correct": correct.get(d["attribute"], "not graded")} for d in decisions])
    print(md_table(rows) + "\n")

    print("## 6. What the API returns\n")
    print(f"`GET /api/runs/{args.run_id}/cells?{urllib.parse.urlencode(query)}`, rows for this cluster. "
          "The review queue is the same call with the default `status=needs_review`.\n")
    print(md_table(pd.DataFrame([{k: c[k] for k in ("cell_id", "attribute", "fused_value", "confidence",
                                                     "confidence_source", "auto_status", "evidence")}
                                 for c in api_cells])) + "\n")
    if detail:
        keep = ("cell_id", "attribute", "fused_value", "confidence", "auto_status", "final_status", "final_value",
                "final_sources", "evidence", "options")
        print(f"`GET /api/runs/{args.run_id}/cells/{city['cell_id']}` (the city conflict), selected fields:\n")
        print("```json\n" + json.dumps({k: detail[k] for k in keep if k in detail}, indent=2) + "\n```")


if __name__ == "__main__":
    main()
