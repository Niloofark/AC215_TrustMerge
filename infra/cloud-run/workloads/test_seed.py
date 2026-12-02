import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import seed


class SeedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.source = root / "seed"
        self.shared = root / "data"
        self.shared.mkdir()
        schema_dir = self.source / seed.BENCHMARK / "input/schemamatching"
        schema_dir.mkdir(parents=True)
        schema = {"properties": {"country": {"x-pydi-taxonomy": "input/schemamatching/taxonomy.csv"}}}
        (schema_dir / "target_schema.json").write_text(json.dumps(schema), encoding="utf-8")
        self.taxonomy = schema_dir / "taxonomy.csv"
        self.taxonomy.write_text("country\nCanada\n", encoding="utf-8")
        self.image = "us-central1-docker.pkg.dev/trustmerge/trustmerge/seed@sha256:" + "a" * 64
        self.benchmark = seed.benchmark_path(self.shared, self.image)
        self.marker = self.benchmark / seed.SEED_MARKER
        ownership = patch.multiple(seed, APP_UID=os.getuid(), APP_GID=os.getgid())
        ownership.start()
        self.addCleanup(ownership.stop)

    def test_repeat_keeps_the_original_file(self):
        seed.seed(self.source, self.shared, self.image)
        seeded = self.benchmark / self.taxonomy.relative_to(self.source)
        inode = seeded.stat().st_ino
        seed.seed(self.source, self.shared, self.image)
        self.assertEqual(seeded.stat().st_ino, inode)
        self.assertEqual(self.marker.read_text(encoding="utf-8").strip(), self.image)

    def test_differing_file_is_preserved(self):
        seed.seed(self.source, self.shared, self.image)
        seeded = self.benchmark / self.taxonomy.relative_to(self.source)
        self.taxonomy.write_text("country\nNew Zealand\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Existing benchmark file differs"):
            seed.seed(self.source, self.shared, self.image)
        self.assertEqual(seeded.read_text(encoding="utf-8"), "country\nCanada\n")
        self.assertEqual(self.marker.read_text(encoding="utf-8").strip(), self.image)

    def test_missing_taxonomy_never_writes_marker(self):
        self.taxonomy.unlink()
        with self.assertRaisesRegex(ValueError, "Missing benchmark taxonomy"):
            seed.seed(self.source, self.shared, self.image)
        self.assertFalse(self.marker.exists())

    def test_retry_corrects_the_job_directory_owner(self):
        jobs = self.shared / "jobs"
        jobs.mkdir()
        with patch.object(seed, "APP_UID", os.getuid() + 1), patch.object(seed.os, "chown") as chown:
            seed.seed(self.source, self.shared, self.image)
        chown.assert_any_call(jobs, os.getuid() + 1, os.getgid())

    def test_next_version_keeps_the_previous_benchmark(self):
        seed.seed(self.source, self.shared, self.image)
        self.taxonomy.write_text("country\nNew Zealand\n", encoding="utf-8")
        next_image = self.image[:-64] + "b" * 64
        seed.seed(self.source, self.shared, next_image)
        path = self.taxonomy.relative_to(self.source)
        next_root = seed.benchmark_path(self.shared, next_image)
        self.assertEqual((self.benchmark / path).read_text(encoding="utf-8"), "country\nCanada\n")
        self.assertEqual((next_root / path).read_text(encoding="utf-8"), "country\nNew Zealand\n")
