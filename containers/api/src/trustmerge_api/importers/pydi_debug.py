"""Convert a PyDI fusion output into a TrustMerge run folder.

PyDI's DataFuser writes `fused.csv` (with `_id` and `_fusion_sources`) and, with debug on,
`debug_fusion.jsonl`: one line per (group, attribute) with every input value, its source
record and dataset, and the resolver output. This script turns those into the run layout
the API reads (see trustmerge_api.runs).

Example, with the MaDI-Bench P1 outputs of the Companies task:

    tm-import-pydi \
        --fused  "MaDI-Bench/use cases/companies/base/output/data_fusion/fused.csv" \
        --debug  "MaDI-Bench/use cases/companies/base/output/data_fusion/debug_fusion.jsonl" \
        --scores "MaDI-Bench/use cases/companies/base/output/data_fusion/fusion_scores_v2.json" \
        --out ../../data/runs/p1_stored --method "P1 (MaDI-Bench stored output)"
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from ..config import PACKAGE_DIR
from ..schema import load_target_schema

# PyDI attribute names that differ from the target schema.
ATTRIBUTE_ALIASES = {"keypeople_name": "keypeople"}


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (list, tuple)):
        return "|".join(_as_text(v) for v in value)
    return str(value)


def read_debug(path: Path) -> tuple[dict[str, str], list[dict], dict[str, str]]:
    """Return (group -> cluster id, candidate rows, attribute -> resolver name)."""
    group_cluster: dict[str, str] = {}
    lines = []
    rules: dict[str, str] = {}
    with path.open(encoding="utf-8") as fh:
        for raw in fh:
            entry = json.loads(raw)
            if entry.get("type") == "header" or "group_id" not in entry:
                continue
            if entry["attribute"] == "_id":
                group_cluster[entry["group_id"]] = _as_text(entry["output"]["value"])
            lines.append(entry)

    candidates = []
    for entry in lines:
        attr = ATTRIBUTE_ALIASES.get(entry["attribute"], entry["attribute"])
        rules.setdefault(attr, entry.get("conflict_resolution_function", ""))
        cluster = group_cluster.get(entry["group_id"])
        if cluster is None:
            continue
        for item in entry.get("inputs", []):
            candidates.append(
                {
                    "cluster_id": cluster,
                    "attribute": attr,
                    "record_id": _as_text(item.get("record_id")),
                    "source": _as_text(item.get("dataset")),
                    "value": _as_text(item.get("value")),
                }
            )
    return group_cluster, candidates, rules


def import_run(
    fused_path: Path,
    debug_path: Path,
    out_dir: Path,
    method: str,
    description: str = "",
    scores_path: Path | None = None,
    cluster_ids: list[str] | None = None,
    schema_path: Path | None = None,
) -> dict:
    attrs = [
        a.name
        for a in load_target_schema(schema_path or PACKAGE_DIR / "resources" / "companies_target_schema.json")
    ]
    fused = pd.read_csv(fused_path, dtype=str, keep_default_na=False, encoding_errors="replace")
    if cluster_ids is not None:
        keep = set(cluster_ids)
        fused = fused[fused["_id"].isin(keep)]
    _, candidates, rules = read_debug(debug_path)
    cluster_set = set(fused["_id"])
    candidates = [c for c in candidates if c["cluster_id"] in cluster_set and c["attribute"] in attrs]

    out_dir.mkdir(parents=True, exist_ok=True)
    columns = ["_id"] + [a for a in attrs if a in fused.columns]
    if "_fusion_sources" in fused.columns:
        columns.append("_fusion_sources")
    fused[columns].to_csv(out_dir / "fused.csv", index=False)

    with (out_dir / "candidates.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["cluster_id", "attribute", "record_id", "source", "value"])
        writer.writeheader()
        writer.writerows(candidates)

    membership = sorted({(c["record_id"], c["source"], c["cluster_id"]) for c in candidates})
    with (out_dir / "membership.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["record_id", "source", "cluster_id"])
        writer.writerows(membership)

    if scores_path is not None:
        shutil.copyfile(scores_path, out_dir / "scores.json")

    meta = {
        "method": method,
        "description": description,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "imported_from": {"fused": str(fused_path), "debug": str(debug_path)},
        "conflict_resolution": {a: rules.get(a, "") for a in attrs},
        "n_entities": len(fused),
        "n_candidates": len(candidates),
    }
    (out_dir / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--fused", type=Path, required=True)
    parser.add_argument("--debug", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="run folder to create")
    parser.add_argument("--method", required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--scores", type=Path)
    parser.add_argument("--clusters", type=Path, help="text file with one cluster id per line to keep")
    args = parser.parse_args(argv)
    ids = None
    if args.clusters:
        ids = [line.strip() for line in args.clusters.read_text().splitlines() if line.strip()]
    meta = import_run(args.fused, args.debug, args.out, args.method, args.description, args.scores, ids)
    print(f"wrote {args.out}: {meta['n_entities']} entities, {meta['n_candidates']} candidates")


if __name__ == "__main__":
    main()
