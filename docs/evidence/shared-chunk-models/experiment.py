"""Compare per-chunk training and one job-local fit using the real matching CLI."""

import argparse
import csv
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from audit import audit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MATCH = ROOT / "containers/matching/cli.py"
BASE = ROOT / "data/raw/madi/use cases/companies/base/input"
SCHEMA = BASE / "schemamatching/target_schema.json"
SOURCE = "dbpedia_hard"
CHUNK = 2_000
SAMPLE = 4_000
SEED = 1
sys.path.insert(0, str(ROOT / "containers/worker/src"))
from tm_worker import inputs


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(cmd, log):
    with log.open("w", encoding="utf-8") as output:
        subprocess.run(cmd, stdout=output, stderr=subprocess.STDOUT, check=True)


def prepare(job, rows, ingestion_python):
    raw = read_csv(
        ROOT / "data/raw/madi/use cases/companies/hard/input/data/dbpedia.csv"
    )
    if rows == 20_000:
        raw += [
            dict(row, id="timing-replay:" + row["id"]) for row in raw[: rows - len(raw)]
        ]
    assert len(raw) == rows and len({r["id"] for r in raw}) == rows
    upload = job / "upload.csv"
    write_csv(upload, raw)
    spec = json.loads(
        (HERE.parent / "ms4-throughput/dbpedia_hard_mapping.json").read_text()
    )
    data = job / "data"
    inputs.copy_benchmark(BASE / "data", data)
    inputs.write_upload(upload, spec["mappings"], SOURCE, data / f"{SOURCE}.csv")
    mapping = job / "schema_mapping.csv"
    mapping.write_text(
        inputs.compose_mapping(
            (ROOT / "data/normalized/schema_mapping.csv").read_text(),
            SOURCE,
            spec["mappings"],
        )
    )
    inputs.check_coverage(data, mapping)
    run(
        [
            ingestion_python,
            "-B",
            ROOT / "containers/ingestion/cli.py",
            "--input-dir",
            BASE,
            "--data-dir",
            data,
            "--mapping",
            mapping,
            "--output-dir",
            job / "normalized",
        ],
        job / "prepare.log",
    )
    sizes = inputs.split_chunks(job / "normalized", SOURCE, job, CHUNK)
    assert sum(sizes) == rows
    (job / "labels-empty").mkdir()


def fit_sample(job):
    folder = job / "fit-input"
    folder.mkdir()
    for path in (job / "normalized").glob("*.csv"):
        if path.stem == SOURCE:
            records = read_csv(path)
            indices = sorted(random.Random(SEED).sample(range(len(records)), SAMPLE))
            write_csv(folder / path.name, [records[i] for i in indices])
        else:
            (folder / path.name).symlink_to(path)
    return folder


def measure(job, mode):
    folder = job / mode
    folder.mkdir()
    labels = [
        "--schema",
        SCHEMA,
        "--labels-dir",
        job / "labels-empty",
        "--workers",
        "1",
    ]
    times = {}

    def step(name, program, args):
        print(f"{job.name} {mode} {name}", flush=True)
        start = time.monotonic()
        run([sys.executable, "-B", program, *args, *labels], folder / f"{name}.log")
        times[name] = round(time.monotonic() - start, 4)

    start = time.monotonic()
    if mode == "shared":
        sample = fit_sample(job)
        fit = folder / "fit"
        for stage in ("block", "score"):
            step(
                f"fit-{stage}",
                MATCH,
                [stage, "--normalized-dir", sample, "--out-dir", fit],
            )
    chunks = []
    for source in sorted((job / "chunks").iterdir()):
        chunk = folder / source.name
        chunk.mkdir()
        normalized = chunk / "normalized"
        normalized.symlink_to(source / "normalized", target_is_directory=True)
        args = ["all", "--normalized-dir", normalized, "--out-dir", chunk / "matching"]
        if mode == "shared":
            step(source.name, HERE / "shared_score.py", [fit, *args])
        else:
            step(source.name, MATCH, [*args, "--model-store", folder / "models"])
        chunks.append(chunk)
    step(
        "merge",
        MATCH,
        [
            "merge",
            "--chunk-dirs",
            *chunks,
            "--added-source",
            SOURCE,
            "--normalized-dir",
            job / "normalized",
            "--out-dir",
            folder / "merged",
        ],
    )
    return {"seconds": round(time.monotonic() - start, 4), "steps": times}


def origin(record):
    return record.removeprefix(SOURCE + ":").removeprefix("timing-replay:")


def evaluate(job, mode):
    membership = read_csv(job / mode / "merged/membership.csv")
    clusters = {r["record_id"]: r["cluster_id"] for r in membership}
    bench = {r["record_id"] for r in membership if r["source"] == "dbpedia"}
    by_cluster = {clusters[record]: record for record in bench}
    assert len(by_cluster) == len(bench)
    upload = read_csv(job / "normalized" / f"{SOURCE}.csv")
    assert {r["record_id"] for r in membership if r["source"] == SOURCE} == {
        r["record_id"] for r in upload
    }
    assert len(clusters) == len(membership)
    fit_ids = {
        origin(r["record_id"]) for r in read_csv(job / "fit-input" / f"{SOURCE}.csv")
    }
    slices = {}
    for i, row in enumerate(upload):
        record = row["record_id"]
        expected = origin(record)
        target = by_cluster.get(clusters[record])
        for key in (
            "all",
            f"chunk-{i // CHUNK:03}",
            "sampled-identity" if expected in fit_ids else "outside-sample",
        ):
            s = slices.setdefault(
                key,
                {
                    "rows": 0,
                    "with_counterpart": 0,
                    "correct": 0,
                    "wrong": 0,
                    "no_counterpart_linked": 0,
                },
            )
            s["rows"] += 1
            s["with_counterpart"] += int(expected in bench)
            s["correct"] += int(expected == target)
            s["wrong"] += int(target is not None and expected != target)
            s["no_counterpart_linked"] += int(
                target is not None and expected not in bench
            )
    checks = {"positive": 0, "negative": 0, "correct_links": 0, "wrong_links": 0}
    for path in sorted((BASE / "entitymatching").glob("*_val.csv")):
        with path.open(newline="") as file:
            for left, right, flag in csv.reader(file):
                same = clusters[left] == clusters[right]
                positive = flag.strip().lower() in {"1", "true"}
                checks["positive" if positive else "negative"] += 1
                checks["correct_links" if positive else "wrong_links"] += int(same)
    return {"upload": slices, "benchmark": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="new directory for this run")
    parser.add_argument(
        "output", type=Path, help="directory for the small evidence JSON"
    )
    parser.add_argument("--rows", type=int, choices=[10_069, 20_000], required=True)
    parser.add_argument("--ingestion-python", required=True, type=Path)
    args = parser.parse_args()
    job = args.scratch.resolve()
    ingestion_python = args.ingestion_python.absolute()
    output = args.output.resolve()
    job.mkdir()
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(job)
    os.environ["TMPDIR"] = str(job)
    prepare(job, args.rows, ingestion_python)
    results = {}
    # Reverse order on the second workload to reduce systematic machine warm-up effects.
    for mode in (
        ("baseline", "shared") if args.rows == 20_000 else ("shared", "baseline")
    ):
        results[mode] = measure(job, mode)
    for mode, result in results.items():
        result.update(evaluate(job, mode))
        folders = sorted((job / mode).glob("[0-9][0-9][0-9]/matching"))
        if mode == "shared":
            folders += [job / mode / "fit"]
        result["model_modes"] = {
            ("fit" if f.name == "fit" else f.parent.name): {
                key: val["mode"]
                for key, val in json.loads((f / "score.json").read_text())[
                    "pairs"
                ].items()
            }
            for f in folders
        }
    results["audit"] = audit(job)
    results["upload_sha256"] = hashlib.sha256(
        (job / "upload.csv").read_bytes()
    ).hexdigest()
    results["sample_sha256"] = hashlib.sha256(
        (job / "fit-input" / f"{SOURCE}.csv").read_bytes()
    ).hexdigest()
    path = output / f"results-{args.rows}.json"
    path.write_text(json.dumps(results, indent=2) + "\n")
    print(path, flush=True)


if __name__ == "__main__":
    main()
