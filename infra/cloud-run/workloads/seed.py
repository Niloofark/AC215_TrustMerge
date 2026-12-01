"""Initialize immutable benchmark files on the shared Cloud Run NFS mount."""

import filecmp
import json
import os
import shutil
import tempfile
from pathlib import Path

APP_UID = 1000
APP_GID = 1000
BENCHMARK = Path("raw/madi/use cases/companies/base")
SEED_MARKER = ".trustmerge-benchmark-image"


def seed(source: Path, shared: Path, image: str) -> None:
    schema_path = source / BENCHMARK / "input/schemamatching/target_schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    for details in schema["properties"].values():
        taxonomy = details.get("x-pydi-taxonomy")
        if taxonomy and not (source / BENCHMARK / taxonomy).is_file():
            raise ValueError(f"Missing benchmark taxonomy: {taxonomy}")
    benchmark_files = sorted(path for path in source.rglob("*") if path.is_file())

    # Set ownership on the managed directories themselves. Retrying also
    # repairs a directory created by an interrupted seed.
    for name in ("jobs", "app_runs", "runs", "reviews", "matching-models"):
        directory = shared / name
        directory.mkdir(exist_ok=True)
        if directory.is_symlink():
            raise ValueError(f"Expected a shared directory: {name}")
        owner = directory.stat()
        if (owner.st_uid, owner.st_gid) != (APP_UID, APP_GID):
            os.chown(directory, APP_UID, APP_GID)

    for path in benchmark_files:
        target = shared / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        # A hard link publishes a complete file without replacing an existing
        # one. Both names are on the same NFS mount and the temporary name is
        # removed even when another seed run wins the race.
        with tempfile.NamedTemporaryFile(dir=target.parent) as staged:
            with path.open("rb") as source_handle:
                shutil.copyfileobj(source_handle, staged)
            staged.flush()
            os.fchmod(staged.fileno(), 0o644)
            os.fsync(staged.fileno())
            try:
                os.link(staged.name, target)
            except FileExistsError:
                if not filecmp.cmp(path, target, shallow=False):
                    raise ValueError(f"Existing benchmark file differs: {target.relative_to(shared)}") from None

    # A worker may start only after this image finishes seeding the share.
    with tempfile.TemporaryDirectory(dir=shared) as scratch:
        marker = Path(scratch) / SEED_MARKER
        marker.write_text(image + "\n", encoding="utf-8")
        marker.chmod(0o644)
        marker.replace(shared / SEED_MARKER)


if __name__ == "__main__":
    seed(Path("/seed"), Path("/data"), os.environ["TM_SEED_IMAGE"])
    print("Benchmark files and shared job folders are ready.")
