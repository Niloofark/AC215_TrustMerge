"""Builds the small benchmark copy the worker's tests and CI use, and the sample upload.

    python make_baseline_small.py [--forbes-rows 1000] [--unlinked-rows 200] [--shared-name-rows 150]
                                  [--seed 20261130]

Writes next to this file (standard library only):
  baseline_small/data/<source>.csv and <source>_metadata.json   forbes, dbpedia and fullcontact
  baseline_small/schema_mapping.csv                             the benchmark's saved mapping
  upload_small.csv and upload_small_spec.json                   30 rows of easy/input/data/forbes.csv, renamed

Rows per source: the first --forbes-rows Forbes rows; the DBpedia and FullContact rows that the benchmark's
entitymatching/*_all.csv files pair with them; and --unlinked-rows seeded rows per source that the gold files
do not link at all; and --shared-name-rows seeded DBpedia and FullContact rows with the same company name (the
benchmark has no gold between those two, and a pair trains only with 100 identical-name pairs). The gold files
only choose which rows to copy. They are never copied.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
COMPANIES = Path("use cases") / "companies"
# source -> (id column, its gold file with the Forbes ID first and the other source's ID second)
SOURCES = {
    "forbes": ("forbes_url", None),
    "dbpedia": ("entity_uri", "forbes_2_dbpedia_all.csv"),
    "fullcontact": ("Attribute_1", "forbes_2_fullcontact_all.csv"),
}
UPLOAD_ROWS = 30
UPLOAD_SOURCE = "upload_small"
# the column holding each source's company name
NAME_COLUMN = {"forbes": "company", "dbpedia": "org_name", "fullcontact": "Attribute_2"}
# easy forbes column -> (upload column, target schema attribute)
UPLOAD_COLUMNS = {
    "id": ("Company ID", "id"),
    "name": ("Company Name", "name"),
    "country": ("Country", "country"),
    "industry": ("Industry", "industry"),
    "assets": ("Assets (bn USD)", "assets"),
    "revenue": ("Revenue (bn USD)", "revenue"),
}


def read_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def write_rows(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def read_gold(path: Path) -> list[tuple[str, str, bool]]:
    with path.open(newline="", encoding="utf-8") as f:
        return [(a, b, label == "True") for a, b, label in csv.reader(f)]


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def shared_name_ids(
    tables: dict, id_of: dict, taken: dict, count: int, rng: random.Random
) -> dict[str, set[str]]:
    """IDs of `count` names that DBpedia and FullContact each hold once and no chosen row holds yet."""
    by_name = {}
    for name in ("dbpedia", "fullcontact"):
        header, rows = tables[name]
        column = header.index(NAME_COLUMN[name])
        groups: dict[str, list[str]] = {}
        for row in rows:
            groups.setdefault(name_key(row[column]), []).append(row[id_of[name]])
        by_name[name] = {k: ids[0] for k, ids in groups.items() if k and len(ids) == 1}
    pool = sorted(
        k
        for k in by_name["dbpedia"].keys() & by_name["fullcontact"].keys()
        if by_name["dbpedia"][k] not in taken["dbpedia"]
        and by_name["fullcontact"][k] not in taken["fullcontact"]
    )
    picked = rng.sample(pool, min(count, len(pool)))
    return {name: {by_name[name][k] for k in picked} for name in ("dbpedia", "fullcontact")}


def build_baseline(
    bench_input: Path, out: Path, forbes_rows: int, unlinked_rows: int, shared_name_rows: int, seed: int
) -> dict[str, int]:
    tables = {name: read_rows(bench_input / "data" / f"{name}.csv") for name in SOURCES}
    id_of = {name: tables[name][0].index(col) for name, (col, _) in SOURCES.items()}
    gold = {
        name: read_gold(bench_input / "entitymatching" / gold_file)
        for name, (_, gold_file) in SOURCES.items()
        if gold_file
    }

    forbes_ids = [row[id_of["forbes"]] for row in tables["forbes"][1]]
    chosen = {"forbes": set(forbes_ids[:forbes_rows])}
    for name, pairs in gold.items():
        chosen[name] = {other for forbes_id, other, _ in pairs if forbes_id in chosen["forbes"]}

    rng = random.Random(seed)
    linked_anywhere = {"forbes": {a for pairs in gold.values() for a, _, label in pairs if label}}
    for name, pairs in gold.items():
        linked_anywhere[name] = {b for _, b, label in pairs if label}
    for name, (_, rows) in tables.items():
        ids = [row[id_of[name]] for row in rows]
        pool = sorted(i for i in ids if i not in chosen[name] and i not in linked_anywhere[name])
        chosen[name] |= set(rng.sample(pool, min(unlinked_rows, len(pool))))

    for name, ids in shared_name_ids(tables, id_of, chosen, shared_name_rows, rng).items():
        chosen[name] |= ids

    counts = {}
    for name, (header, rows) in tables.items():
        kept = [row for row in rows if row[id_of[name]] in chosen[name]]
        write_rows(out / "data" / f"{name}.csv", header, kept)
        shutil.copyfile(
            bench_input / "data" / f"{name}_metadata.json", out / "data" / f"{name}_metadata.json"
        )
        counts[name] = len(kept)
    return counts


def build_upload(easy_forbes: Path, out_csv: Path, out_spec: Path) -> None:
    header, rows = read_rows(easy_forbes)
    index = {name: header.index(name) for name in UPLOAD_COLUMNS}
    renamed = [UPLOAD_COLUMNS[name][0] for name in UPLOAD_COLUMNS]
    write_rows(
        out_csv, renamed, [[row[index[name]] for name in UPLOAD_COLUMNS] for row in rows[:UPLOAD_ROWS]]
    )
    spec = {
        "source_name": UPLOAD_SOURCE,
        "mappings": [
            {"source_column": col, "target_column": target} for col, target in UPLOAD_COLUMNS.values()
        ],
        "matching_method": "splink",
        "fusion_method": "tuned",
    }
    out_spec.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--forbes-rows", type=int, default=1000)
    ap.add_argument("--unlinked-rows", type=int, default=200)
    ap.add_argument("--shared-name-rows", type=int, default=150)
    ap.add_argument("--seed", type=int, default=20261130)
    ap.add_argument("--bench", type=Path, default=REPO / "data" / "raw" / "madi")
    ap.add_argument("--mapping", type=Path, default=REPO / "data" / "normalized" / "schema_mapping.csv")
    ap.add_argument("--out", type=Path, default=HERE)
    args = ap.parse_args(argv)

    companies = args.bench / COMPANIES
    counts = build_baseline(
        companies / "base" / "input",
        args.out / "baseline_small",
        args.forbes_rows,
        args.unlinked_rows,
        args.shared_name_rows,
        args.seed,
    )
    shutil.copyfile(args.mapping, args.out / "baseline_small" / "schema_mapping.csv")
    build_upload(
        companies / "easy" / "input" / "data" / "forbes.csv",
        args.out / "upload_small.csv",
        args.out / "upload_small_spec.json",
    )
    print("rows per source:", counts)


if __name__ == "__main__":
    main()
