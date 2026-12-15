"""Run one cold-cache matching variant, from the first chunk through the final merge."""

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCENARIO = ROOT / "data/raw/madi/use cases/companies"
SCHEMA = SCENARIO / "base/input/schemamatching/target_schema.json"
SOURCE = "dbpedia_hard"


def prepare(job, rows, ingestion_python):
    sys.path.insert(0, str(ROOT / "containers/worker/src"))
    from tm_worker import inputs

    job.mkdir(parents=True)
    upload = job / "upload.csv"
    with (
        (SCENARIO / "hard/input/data/dbpedia.csv").open(newline="") as src,
        upload.open("w", newline="") as dst,
    ):
        reader = csv.DictReader(src)
        records = list(reader)
        assert len(records) == 10_069
        extra = [
            dict(r, id="timing-replay:" + r["id"])
            for r in records[: rows - len(records)]
        ]
        writer = csv.DictWriter(dst, fieldnames=reader.fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records + extra)
    spec = json.loads(
        (HERE.parent / "ms4-throughput/dbpedia_hard_mapping.json").read_text()
    )
    mapping = job / "mapping.csv"
    data = job / "data"
    inputs.copy_benchmark(SCENARIO / "base/input/data", data)
    inputs.write_upload(upload, spec["mappings"], SOURCE, data / (SOURCE + ".csv"))
    mapping.write_text(
        inputs.compose_mapping(
            (ROOT / "data/normalized/schema_mapping.csv").read_text(),
            SOURCE,
            spec["mappings"],
        )
    )
    inputs.check_coverage(data, mapping)
    with (job / "prepare.log").open("w") as log:
        subprocess.run(
            [
                ingestion_python,
                "-B",
                ROOT / "containers/ingestion/cli.py",
                "--input-dir",
                SCENARIO / "base/input",
                "--data-dir",
                data,
                "--mapping",
                mapping,
                "--output-dir",
                job / "normalized",
            ],
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    sizes = inputs.split_chunks(job / "normalized", SOURCE, job, 2000)
    assert sum(sizes) == rows
    (job / "labels-empty").mkdir()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scratch", type=Path)
    ap.add_argument("rows", type=int, choices=[10069, 20000])
    ap.add_argument("arm", choices=["baseline", "early", "reuse", "both"])
    ap.add_argument("--trial", type=int, default=1)
    ap.add_argument("--ingestion-python", required=True, type=Path)
    args = ap.parse_args()
    scratch = args.scratch.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    ingestion_python = args.ingestion_python.absolute()
    os.chdir(scratch)
    os.environ["TMPDIR"] = str(scratch)
    job = scratch / str(args.rows)
    if not job.exists():
        prepare(job, args.rows, ingestion_python)
    out = job / f"{args.arm}-{args.trial}"
    out.mkdir()
    dirs = []
    steps = {}
    common = [
        "--schema",
        SCHEMA,
        "--labels-dir",
        job / "labels-empty",
        "--workers",
        "1",
    ]

    def invoke(tag, args_cli):
        started = time.perf_counter()
        print(job.name, out.name, tag, flush=True)
        with (out / f"{tag}.log").open("w") as log:
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    HERE / "variant.py",
                    args.arm,
                    out,
                    *args_cli,
                    *common,
                ],
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        steps[tag] = round(time.perf_counter() - started, 4)

    start = time.perf_counter()
    for source in sorted((job / "chunks").iterdir()):
        chunk = out / source.name
        chunk.mkdir()
        (chunk / "normalized").symlink_to(
            source / "normalized", target_is_directory=True
        )
        invoke(
            chunk.name,
            [
                "all",
                "--normalized-dir",
                chunk / "normalized",
                "--out-dir",
                chunk / "matching",
                "--model-store",
                out / "models",
            ],
        )
        dirs.append(chunk)
    invoke(
        "merge",
        [
            "merge",
            "--chunk-dirs",
            *dirs,
            "--added-source",
            SOURCE,
            "--normalized-dir",
            job / "normalized",
            "--out-dir",
            out / "merged",
        ],
    )
    result = {
        "seconds": round(time.perf_counter() - start, 4),
        "steps": steps,
        "rows": args.rows,
        "arm": args.arm,
        "trial": args.trial,
        "upload_sha256": hashlib.sha256((job / "upload.csv").read_bytes()).hexdigest(),
    }
    (out / "timing.json").write_text(json.dumps(result, indent=2) + "\n")
    print(job.name, out.name, result["seconds"], "seconds", flush=True)


if __name__ == "__main__":
    main()
