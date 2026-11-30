"""Mapping composition, the coverage check before ingestion, and the stage environments."""

from __future__ import annotations

import csv
import io

import pytest
from jobkit import BENCH_MAPPING, MAPPINGS, write_rows

from tm_worker import inputs, stages, tasks


def rows_of(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


class TestComposeMapping:
    def test_the_benchmark_rows_stay_and_the_confirmed_rows_are_added(self):
        rows = rows_of(inputs.compose_mapping(BENCH_MAPPING, "acme_list", MAPPINGS))
        assert [r["source_dataset"] for r in rows].count("forbes") == 2
        mine = [r for r in rows if r["source_dataset"] == "acme_list"]
        assert [(r["source_column"], r["target_column"]) for r in mine] == [
            ("Company ID", "id"),
            ("Company Name", "name"),
            ("Country", "country"),
        ]
        assert {(r["target_dataset"], r["score"], r["notes"]) for r in mine} == {
            ("target_schema", "1.0", "confirmed")
        }

    def test_rows_of_the_same_source_in_the_benchmark_mapping_are_replaced(self):
        stale = BENCH_MAPPING + "acme_list,old,target_schema,city,0.95,llm_based_matching\n"
        rows = rows_of(inputs.compose_mapping(stale, "acme_list", MAPPINGS))
        assert "old" not in {r["source_column"] for r in rows}

    def test_an_empty_benchmark_mapping_still_gets_a_header(self):
        rows = rows_of(inputs.compose_mapping("", "acme_list", MAPPINGS))
        assert len(rows) == 3 and set(rows[0]) >= {"source_dataset", "source_column", "notes"}


class TestCoverage:
    def test_a_source_without_mapping_rows_is_refused(self, tmp_path):
        data = tmp_path / "data"
        write_rows(data / "mystery.csv", ["a"], [["1"]])
        mapping = tmp_path / "m.csv"
        mapping.write_text(BENCH_MAPPING)
        with pytest.raises(inputs.InputError, match="mystery") as caught:
            inputs.check_coverage(data, mapping)
        assert caught.value.code == "mapping_incomplete"

    def test_a_source_with_no_id_row_is_refused(self, tmp_path):
        data = tmp_path / "data"
        write_rows(data / "forbes.csv", ["a"], [["1"]])
        mapping = tmp_path / "m.csv"
        mapping.write_text(
            "source_dataset,source_column,target_dataset,target_column\nforbes,a,target_schema,name\n"
        )
        with pytest.raises(inputs.InputError, match="id"):
            inputs.check_coverage(data, mapping)

    def test_full_coverage_passes(self, tmp_path):
        data = tmp_path / "data"
        write_rows(data / "forbes.csv", ["a"], [["1"]])
        mapping = tmp_path / "m.csv"
        mapping.write_text(BENCH_MAPPING)
        inputs.check_coverage(data, mapping)


class TestPrepareRefusesBeforeIngestion:
    def test_a_mapping_without_an_id_fails_the_job_and_ingestion_never_runs(self, world):
        job_id = world.make_job()
        spec = world.jobs / job_id / "spec.json"
        text = spec.read_text().replace('"target_column": "id"', '"target_column": "city"')
        spec.write_text(text)
        with pytest.raises(inputs.InputError):
            tasks.prepare(job_id)
        record = world.record(job_id)
        assert (record["state"], record["error_code"]) == ("failed", "mapping_incomplete")
        assert world.calls() == []  # ingestion, which would ask Gemini, never started

    def test_a_benchmark_source_with_no_saved_mapping_fails_before_ingestion(self, world):
        mapping = world.root / "bench-mapping.csv"
        kept = [line for line in mapping.read_text().splitlines() if not line.startswith("fullcontact")]
        mapping.write_text("\n".join(kept) + "\n")
        job_id = world.make_job()
        with pytest.raises(inputs.InputError, match="fullcontact"):
            tasks.prepare(job_id)
        assert world.record(job_id)["error_code"] == "mapping_incomplete"
        assert world.calls() == []  # ingestion would have called Gemini for fullcontact

    def test_a_mapped_column_missing_from_the_upload_fails_the_job(self, world):
        job_id = world.make_job()
        upload = world.jobs / job_id / "input" / "upload.csv"
        upload.write_text(upload.read_text().replace("Country", "Land", 1))
        with pytest.raises(inputs.InputError, match="Country"):
            tasks.prepare(job_id)
        assert world.record(job_id)["error_code"] == "mapping_incomplete"
        assert world.calls() == []

    def test_a_source_named_like_a_benchmark_source_is_refused(self, world):
        job_id = world.make_job(source="forbes")
        with pytest.raises(inputs.InputError):
            tasks.prepare(job_id)
        assert world.record(job_id)["state"] == "failed"
        assert world.calls() == []


class TestStageEnvironment:
    def test_no_google_variable_reaches_any_stage(self, world, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
        monkeypatch.setenv("CLOUDSDK_CONFIG", "/cloud")
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-123")
        job_id = world.make_job(rows=300, matching="splink", fusion="tuned")
        world.work()
        assert world.record(job_id)["state"] == "succeeded"
        names = {name for call in world.calls() for name in call["env"]}
        assert names and not {n for n in names if n.startswith(("GOOGLE", "CLOUDSDK", "GCP", "GCLOUD"))}
        assert "OPENROUTER_API_KEY" not in names  # a splink job never sees the Jev key
        assert "PATH" in names

    def test_the_jev_variables_reach_only_the_jev_stages(self):
        env = {
            "PATH": "/bin",
            "OPENROUTER_API_KEY": "k",
            "TM_JEV_MODEL": "m",
            "GOOGLE_APPLICATION_CREDENTIALS": "/c",
        }
        assert set(stages.stage_env(env)) == {"PATH"}
        assert set(stages.stage_env(env, jev=True)) == {"PATH", "OPENROUTER_API_KEY", "TM_JEV_MODEL"}
