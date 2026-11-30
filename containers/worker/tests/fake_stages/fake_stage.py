"""Stands in for the ingestion, matching, Jev-matching and fusion tools in the worker's tests.

Usage: fake_stage.py <tool> <control dir> <the tool's real arguments>. It records each call in
<control dir>/calls.jsonl, then follows <control dir>/control.json (see CONTROL below) and writes the files
the next stage needs, small but shaped like the real ones.
"""

import csv
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# CONTROL: {"exit": {key: code}, "sleep": {key: seconds}, "child": [key], "ignore_term": [key],
#           "flood": {key: lines}, "skip": [key], "run_id": "wrong-id"}. A key is the tool ("ingestion",
#           "match",
#           "merge", "jev-match", "fusion") or "tool:kkk" for one chunk.
BENCH = {"forbes", "dbpedia", "fullcontact"}


def options(args: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    name = None
    for arg in args:
        if arg.startswith("--"):
            name = arg
            out[name] = []
        elif name:
            out[name].append(arg)
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows_of(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fields: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def ingestion(opts: dict[str, list[str]]) -> None:
    data, mapping, out = (
        Path(opts["--data-dir"][0]),
        Path(opts["--mapping"][0]),
        Path(opts["--output-dir"][0]),
    )
    rules = rows_of(mapping)
    for path in sorted(data.glob("*.csv")):
        mine = {r["target_column"]: r["source_column"] for r in rules if r["source_dataset"] == path.stem}
        if "id" not in mine:
            print(f"GEMINI would be called for {path.stem}", file=sys.stderr)
            sys.exit(9)
        rows = rows_of(path)
        write_csv(
            out / path.name,
            ["record_id", "source", "name"],
            [[r[mine["id"]], path.stem, r.get(mine.get("name", ""), "")] for r in rows],
        )
    shutil.copyfile(mapping, out / "schema_mapping.csv")
    (out / "sources.json").write_text("{}")
    (out / "manifest.json").write_text("{}")


def upload_source(folder: Path) -> str:
    return next(p.stem for p in sorted(folder.glob("*.csv")) if p.stem not in BENCH | {"schema_mapping"})


def matching_all(opts: dict[str, list[str]], key: str) -> dict:
    norm, out = Path(opts["--normalized-dir"][0]), Path(opts["--out-dir"][0])
    store = Path(opts["--model-store"][0])
    source = upload_source(norm)
    out.mkdir(parents=True, exist_ok=True)
    records = [r["record_id"] for p in sorted(norm.glob("*.csv")) for r in rows_of(p)]
    write_csv(
        out / "membership.csv", ["record_id", "cluster_id"], [[r, f"c{i:05d}"] for i, r in enumerate(records)]
    )
    write_csv(out / "pairs.csv", ["record_id_l", "record_id_r", "match_probability"], [])
    write_csv(out / "candidates.csv", ["record_id_l", "record_id_r"], [])
    (out / "metrics.json").write_text(json.dumps({"chunk": key}))
    pairs = {}
    for other in sorted(BENCH):
        name = "__".join(sorted([other, source]))
        folder = store / name / f"key{key.replace(':', '')}{other[:2]}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.json").write_text("{}")
        pairs[name] = {"key": folder.name, "loaded": False}
    shared = store / "dbpedia__forbes" / "sharedbenchmarkkey"
    shared.mkdir(parents=True, exist_ok=True)
    pairs["dbpedia__forbes"] = {"key": shared.name, "loaded": True}
    (out / "score.json").write_text(json.dumps({"model_store": {"path": str(store), "pairs": pairs}}))
    return {"upload_rows": len(rows_of(norm / f"{source}.csv"))}


def matching_merge(opts: dict[str, list[str]]) -> None:
    out, norm = Path(opts["--out-dir"][0]), Path(opts["--normalized-dir"][0])
    out.mkdir(parents=True, exist_ok=True)
    sources = [p for p in sorted(norm.glob("*.csv")) if p.stem != "schema_mapping"]
    records = [r["record_id"] for p in sources for r in rows_of(p)]
    write_csv(
        out / "membership.csv", ["record_id", "cluster_id"], [[r, f"c{i:05d}"] for i, r in enumerate(records)]
    )
    write_csv(out / "pairs.csv", ["record_id_l", "record_id_r", "match_probability"], [])
    (out / "metrics.json").write_text("{}")
    (out / "manifest.json").write_text("{}")
    (out / "merge.json").write_text(json.dumps({"chunks": len(opts["--chunk-dirs"])}))


def fusion(opts: dict[str, list[str]], control: dict) -> None:
    run_id = opts["--run-id"][0]
    run = Path(opts["--out-root"][0]) / run_id
    run.mkdir(parents=True)
    write_csv(run / "fused.csv", ["_id", "name"], [["c1", "Acme"]])
    write_csv(run / "candidates.csv", ["_id", "score"], [["c1", "0.9"]])
    meta = {"method": "Fusion tuned", "added_source": opts["--added-source"][0], "started_from": "app"}
    if "run_id" in control:  # real run.json has no run_id; this lets a test plant a wrong one
        meta["run_id"] = control["run_id"]
    (run / "run.json").write_text(json.dumps(meta))


def main() -> None:
    tool, control_dir, args = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    control_file = control_dir / "control.json"
    control = json.loads(control_file.read_text()) if control_file.exists() else {}
    opts = options(args)
    kind = {"matching": "merge" if args and args[0] == "merge" else "match"}.get(tool, tool)
    where = (opts.get("--out-dir") or opts.get("--chunk-dir") or [""])[0]
    chunk = Path(where).parent.name if kind in ("match", "jev-match") and where else ""
    if kind == "jev-match":
        chunk = Path(where).name
    keys = [f"{kind}:{chunk}", kind] if chunk else [kind]
    call = {"kind": kind, "key": keys[0], "args": args, "env": sorted(os.environ)}
    if kind == "match":
        norm = Path(opts["--normalized-dir"][0])
        call["normalized"] = {
            p.name: {"sha256": sha256(p), "rows": len(rows_of(p))} for p in sorted(norm.glob("*.csv"))
        }
    with (control_dir / "calls.jsonl").open("a") as f:
        f.write(json.dumps(call) + "\n")

    def setting(name: str, default=None):
        for k in keys:
            if k in control.get(name, {}):
                return control[name][k]
        return default

    if any(k in control.get("ignore_term", []) for k in keys):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if any(k in control.get("child", []) for k in keys):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (control_dir / "pids.json").write_text(json.dumps([os.getpid(), child.pid]))
        time.sleep(120)
    for _ in range(setting("flood", 0)):
        print("x" * 79)
    time.sleep(setting("sleep", 0))
    code = setting("exit", 0)
    if code:
        print("fake failure: SECRET-DETAIL /private/path", file=sys.stderr)
        sys.exit(code)
    if any(k in control.get("skip", []) for k in keys):
        return
    if kind == "ingestion":
        ingestion(opts)
    elif kind == "match":
        matching_all(opts, keys[0])
    elif kind == "merge":
        matching_merge(opts)
    elif kind == "jev-match":
        out = Path(opts["--chunk-dir"][0]) / "matching"
        write_csv(out / "jev_pairs.csv", ["record_id_l", "record_id_r", "match_probability"], [])
        (out / "jev.json").write_text(json.dumps({"cost_usd": 0.0}))
    elif kind == "fusion":
        fusion(opts, control)


if __name__ == "__main__":
    main()
