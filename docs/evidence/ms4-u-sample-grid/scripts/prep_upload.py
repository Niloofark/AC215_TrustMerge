"""Build a 2,000-row chunk of the hard DBpedia upload the way the worker does (tasks.prepare_files)."""
import json, sys, subprocess
from pathlib import Path
wt, job = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(wt / "containers/worker/src"))
from tm_worker import inputs
base = wt / "data/raw/madi/use cases/companies/base/input"
spec = json.loads((wt / "docs/evidence/ms4-throughput/dbpedia_hard_mapping.json").read_text())
source, mappings = spec["source_name"], spec["mappings"]
(job / "input").mkdir(parents=True, exist_ok=True)
(job / "input/upload.csv").write_bytes((wt / "data/raw/madi/use cases/companies/hard/input/data/dbpedia.csv").read_bytes())
data = job / "input/data"
bench = inputs.copy_benchmark(base / "data", data)
inputs.write_upload(job / "input/upload.csv", mappings, source, data / f"{source}.csv")
mapping_csv = job / "input/schema_mapping.csv"
mapping_csv.write_text(inputs.compose_mapping((wt / "data/normalized/schema_mapping.csv").read_text(encoding="utf-8"), source, mappings), encoding="utf-8")
inputs.check_coverage(data, mapping_csv)
(job / "labels-empty").mkdir(exist_ok=True)
ing = wt / "containers/ingestion"
cmd = [str(ing / ".venv/bin/python"), str(ing / "cli.py"), "--input-dir", str(base), "--data-dir", str(data), "--mapping", str(mapping_csv), "--output-dir", str(job / "normalized")]
subprocess.run(cmd, check=True, cwd=ing)
print("benchmark:", bench, "chunks:", inputs.split_chunks(job / "normalized", source, job, 2000))
