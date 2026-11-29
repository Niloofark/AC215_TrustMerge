"""Step 0: inspect the MaDI-Bench Companies files that the fusion work depends on.

Run this once after cloning the benchmark, and share the printed report with the team.
It tells us the exact column names and XML structure, which the adapter code needs.

Usage:
    python -m fusion_engine.inspect_benchmark --bench "/path/to/MaDI-Bench" --out inspect_report.txt
"""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

TASK = Path("use cases") / "companies" / "base"
FOLDERS = [
    "input/data",
    "input/schemamatching",
    "input/entitymatching",
    "input/fusion",
    "input/normalization",
    "output",
]


def describe_csv(path: Path) -> str:
    df = pd.read_csv(path, nrows=5)
    n_rows = sum(1 for _ in open(path, encoding="utf-8", errors="replace")) - 1
    return (
        f"  rows (approx): {n_rows}\n  columns: {list(df.columns)}\n"
        f"  head:\n{df.head(3).to_string(max_colwidth=40)}\n"
    )


def describe_json(path: Path) -> str:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        preview = {k: (type(v).__name__) for k, v in list(data.items())[:20]}
        return f"  top-level keys: {preview}\n  sample: {json.dumps(data, default=str)[:800]}\n"
    if isinstance(data, list):
        return f"  list of {len(data)} items; first: {json.dumps(data[0], default=str)[:800]}\n"
    return f"  value: {str(data)[:300]}\n"


def describe_xml(path: Path) -> str:
    root = ET.parse(path).getroot()
    children = list(root)
    lines = [f"  root tag: <{root.tag}> attrs={root.attrib} children={len(children)}"]
    if children:
        first = children[0]
        lines.append("  first child (structure):")
        lines.append("    " + ET.tostring(first, encoding="unicode")[:1500].replace("\n", "\n    "))
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True, help="Path to the cloned MaDI-Bench repository")
    ap.add_argument("--out", default="inspect_report.txt")
    args = ap.parse_args()

    task_dir = Path(args.bench) / TASK
    report = [f"Inspecting {task_dir}\n"]
    for folder in FOLDERS:
        d = task_dir / folder
        report.append("=" * 80 + f"\n{folder}\n" + "=" * 80)
        if not d.exists():
            report.append("  (missing)\n")
            continue
        for path in sorted(p for p in d.rglob("*") if p.is_file()):
            report.append(f"\n--- {path.relative_to(task_dir)} ({path.stat().st_size:,} bytes)")
            try:
                if path.suffix == ".csv":
                    report.append(describe_csv(path))
                elif path.suffix == ".json":
                    report.append(describe_json(path))
                elif path.suffix == ".xml":
                    report.append(describe_xml(path))
            except Exception as exc:  # report and keep going
                report.append(f"  could not parse: {exc}\n")

    text = "\n".join(report)
    Path(args.out).write_text(text, encoding="utf-8")
    print(text[:20000])
    print(f"\nFull report written to {args.out}")


if __name__ == "__main__":
    main()
