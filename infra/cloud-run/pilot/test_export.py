"""Check the pilot export and retention clock without Google credentials."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import run


class ExportTests(unittest.TestCase):
    def test_zip_requires_exactly_one_synthetic_company(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ("candidates.csv", "membership.csv", "run.json"):
                (work / name).touch()
            for copies in (0, 2, 1):
                with self.subTest(copies=copies):
                    with (work / "fused.csv").open("w", newline="", encoding="utf-8") as stream:
                        csv.writer(stream).writerows([["name"], ["Unrelated"]] + [[run.COMPANY]] * copies)
                    archive = work / "result.zip"
                    if copies != 1:
                        with self.assertRaises(ValueError):
                            run.export_run(work, archive)
                        self.assertFalse(archive.exists())
                    else:
                        self.assertEqual(run.export_run(work, archive), 2)
                        with ZipFile(archive) as result:
                            self.assertCountEqual(result.namelist(), ["fused.csv", "candidates.csv", "membership.csv", "run.json"])

    def test_utc_creation_time_is_serialized_as_rfc3339(self):
        job = "0123456789abcdef"
        for stamp in ("2026-12-02T03:59:39Z", "20261202T035939Z", "2026-12-02T03:59:39+00:00"):
            with self.subTest(stamp=stamp):
                self.assertEqual(run.destination(job, stamp).created_at, "2026-12-02T03:59:39Z")
        for stamp in ("2026-12-02", "2026-12-02T03:59:39-08:00", "invalid"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                run.destination(job, stamp)

    def test_bad_cloud_settings_fail_before_staging_or_running(self):
        with patch("sys.argv", ["pilot"]), patch.dict("os.environ", {"PILOT_JOB_ID": "../bad", "PILOT_CREATED_AT": "2026-12-02T03:59:39Z"}):
            with self.assertRaisesRegex(ValueError, "job ID"):
                run.main()
