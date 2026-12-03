"""Splitting an upload into chunks, ID prefixes and the benchmark copies."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import jsonschema
import pytest
from jobkit import write_rows

from tm_worker import inputs, tasks

SHARED = Path(__file__).resolve().parents[4] / "docs" / "shared_formats"
CHUNK_SCHEMA = json.loads((SHARED / "job_chunk.schema.json").read_text())


def normalized_folder(root: Path, rows: int, source: str = "acme_list") -> Path:
    folder = root / "normalized"
    for name in ("forbes", "dbpedia"):
        write_rows(
            folder / f"{name}.csv",
            ["record_id", "source", "name"],
            [[f"{name}:{i}", name, f"N{i}"] for i in range(7)],
        )
    write_rows(
        folder / f"{source}.csv",
        ["record_id", "source", "name"],
        [[f"{source}:{i}", source, f"U{i}"] for i in range(rows)],
    )
    (folder / "schema_mapping.csv").write_text("source_dataset,source_column\nforbes,x\n")
    (folder / "sources.json").write_text("{}")
    return folder


def ids(path: Path) -> list[str]:
    with path.open(newline="") as f:
        return [r["record_id"] for r in csv.DictReader(f)]


class TestSplit:
    def test_4500_rows_give_chunks_of_2000_2000_and_500(self, tmp_path):
        norm = normalized_folder(tmp_path, 4500)
        sizes = inputs.split_chunks(norm, "acme_list", tmp_path / "job", 2000)
        assert sizes == [2000, 2000, 500]
        for k, size in enumerate(sizes):
            folder = tmp_path / "job" / "chunks" / f"{k:03d}" / "normalized"
            assert len(ids(folder / "acme_list.csv")) == size

    def test_every_upload_row_lands_in_exactly_one_chunk_in_order(self, tmp_path):
        norm = normalized_folder(tmp_path, 450)
        inputs.split_chunks(norm, "acme_list", tmp_path / "job", 200)
        seen = [
            i
            for k in range(3)
            for i in ids(tmp_path / "job" / "chunks" / f"{k:03d}" / "normalized" / "acme_list.csv")
        ]
        assert seen == [f"acme_list:{i}" for i in range(450)]

    def test_the_benchmark_files_are_byte_identical_in_every_chunk(self, tmp_path):
        norm = normalized_folder(tmp_path, 450)
        inputs.split_chunks(norm, "acme_list", tmp_path / "job", 200)
        for k in range(3):
            folder = tmp_path / "job" / "chunks" / f"{k:03d}" / "normalized"
            for name in ("forbes.csv", "dbpedia.csv"):
                assert (folder / name).read_bytes() == (norm / name).read_bytes()
            assert sorted(p.name for p in folder.iterdir()) == ["acme_list.csv", "dbpedia.csv", "forbes.csv"]

    def test_an_exact_multiple_makes_no_empty_chunk(self, tmp_path):
        norm = normalized_folder(tmp_path, 400)
        assert inputs.split_chunks(norm, "acme_list", tmp_path / "job", 200) == [200, 200]

    def test_one_row_makes_one_chunk(self, tmp_path):
        norm = normalized_folder(tmp_path, 1)
        assert inputs.split_chunks(norm, "acme_list", tmp_path / "job", 200) == [1]

    def test_a_value_with_a_comma_and_a_newline_survives(self, tmp_path):
        norm = normalized_folder(tmp_path, 0)
        write_rows(
            norm / "acme_list.csv",
            ["record_id", "source", "name"],
            [["acme_list:1", "acme_list", 'A, "B"\nC']],
        )
        inputs.split_chunks(norm, "acme_list", tmp_path / "job", 200)
        with (tmp_path / "job" / "chunks" / "000" / "normalized" / "acme_list.csv").open(newline="") as f:
            assert next(iter(csv.DictReader(f)))["name"] == 'A, "B"\nC'


class TestWriteUpload:
    MAPPINGS = (
        {"source_column": "Company ID", "target_column": "id"},
        {"source_column": "Company Name", "target_column": "name"},
    )

    def test_ids_get_the_source_prefix_unless_they_have_it(self, tmp_path):
        up = tmp_path / "up.csv"
        write_rows(
            up,
            ["Company ID", "Company Name", "Other"],
            [["1", "A", "x"], ["acme_list:2", "B", "y"], [" 3 ", "C", "z"]],
        )
        out = tmp_path / "out.csv"
        assert inputs.write_upload(up, self.MAPPINGS, "acme_list", out) == 3
        with out.open(newline="") as f:
            rows = list(csv.DictReader(f))
        assert [r["Company ID"] for r in rows] == ["acme_list:1", "acme_list:2", "acme_list:3"]
        assert list(rows[0]) == ["Company ID", "Company Name"]  # unmapped columns are dropped

    def test_a_byte_order_mark_does_not_spoil_the_first_column(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_bytes(b"\xef\xbb\xbfCompany ID,Company Name\n1,A\n")
        assert inputs.write_upload(up, self.MAPPINGS, "s", tmp_path / "out.csv") == 1

    def test_duplicate_headers_keep_the_api_mangled_column_values(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_text("Company ID,Company Name,Company Name\n001,API_VALUE,WORKER_VALUE\n")
        mappings = (
            self.MAPPINGS[0],
            {"source_column": "Company Name.1", "target_column": "name"},
        )
        out = tmp_path / "out.csv"
        assert inputs.write_upload(up, mappings, "s", out) == 1
        with out.open(newline="") as handle:
            assert next(csv.DictReader(handle)) == {
                "Company ID": "s:001",
                "Company Name.1": "WORKER_VALUE",
            }

    def test_invalid_utf8_is_replaced_like_the_api(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_bytes(b"Company ID,Company Name\n001,bad-\xff-name\n")
        out = tmp_path / "out.csv"
        assert inputs.write_upload(up, self.MAPPINGS, "s", out) == 1
        with out.open(newline="", encoding="utf-8") as handle:
            assert next(csv.DictReader(handle))["Company Name"] == "bad-\ufffd-name"

    def test_duplicate_header_suffixes_do_not_take_a_later_real_header(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_text("Company ID,Company Name,Company Name,Company Name.1\n001,A,B,C\n")
        mappings = (
            self.MAPPINGS[0],
            {"source_column": "Company Name.2", "target_column": "name"},
            {"source_column": "Company Name.1", "target_column": "city"},
        )
        out = tmp_path / "out.csv"
        inputs.write_upload(up, mappings, "s", out)
        with out.open(newline="") as handle:
            assert next(csv.DictReader(handle)) == {
                "Company ID": "s:001",
                "Company Name.2": "B",
                "Company Name.1": "C",
            }

    def test_bom_and_blank_lines_are_skipped_like_the_api(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_bytes(b"\xef\xbb\xbfCompany ID,Company Name\n\n001,A\n   \n002,B\n")
        out = tmp_path / "out.csv"
        assert inputs.write_upload(up, self.MAPPINGS, "s", out) == 2
        with out.open(newline="") as handle:
            assert list(csv.DictReader(handle)) == [
                {"Company ID": "s:001", "Company Name": "A"},
                {"Company ID": "s:002", "Company Name": "B"},
            ]

    def test_extra_values_are_dropped_and_short_rows_are_padded(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_text("Company ID,Company Name,City\n001,A,Canada,EXTRA\n002,B\n")
        mappings = (*self.MAPPINGS, {"source_column": "City", "target_column": "city"})
        out = tmp_path / "out.csv"
        inputs.write_upload(up, mappings, "s", out)
        with out.open(newline="") as handle:
            assert list(csv.DictReader(handle)) == [
                {"Company ID": "s:001", "Company Name": "A", "City": "Canada"},
                {"Company ID": "s:002", "Company Name": "B", "City": ""},
            ]

    def test_malformed_quoting_is_an_ingestion_failure(self, tmp_path):
        up = tmp_path / "up.csv"
        up.write_text('Company ID,Company Name\n001,"unfinished\n')
        with pytest.raises(inputs.InputError, match="malformed") as caught:
            inputs.write_upload(up, self.MAPPINGS, "s", tmp_path / "out.csv")
        assert caught.value.code == "ingestion_failed"

    def test_a_field_above_the_standard_library_default_limit_is_accepted(self, tmp_path):
        up = tmp_path / "up.csv"
        value = "x" * 140_000
        up.write_text(f"Company ID,Company Name\n001,{value}\n")
        out = tmp_path / "out.csv"
        assert inputs.write_upload(up, self.MAPPINGS, "s", out) == 1
        assert out.read_text().splitlines() == ["Company ID,Company Name", f"s:001,{value}"]

    def test_an_empty_id_is_refused(self, tmp_path):
        up = tmp_path / "up.csv"
        write_rows(up, ["Company ID", "Company Name"], [["", "A"]])
        with pytest.raises(inputs.InputError, match="empty ID"):
            inputs.write_upload(up, self.MAPPINGS, "s", tmp_path / "out.csv")

    def test_no_id_mapping_is_refused(self, tmp_path):
        up = tmp_path / "up.csv"
        write_rows(up, ["Company Name"], [["A"]])
        with pytest.raises(inputs.InputError) as caught:
            inputs.write_upload(
                up, [{"source_column": "Company Name", "target_column": "name"}], "s", tmp_path / "o.csv"
            )
        assert caught.value.code == "mapping_incomplete"

    def test_copy_benchmark_copies_the_csvs_and_metadata_only(self, tmp_path):
        src = tmp_path / "src"
        write_rows(src / "forbes.csv", ["a"], [["1"]])
        (src / "forbes_metadata.json").write_text("{}")
        (src / "notes.txt").write_text("not copied")
        assert inputs.copy_benchmark(src, tmp_path / "dest") == ["forbes"]
        assert sorted(p.name for p in (tmp_path / "dest").iterdir()) == ["forbes.csv", "forbes_metadata.json"]


class TestPrepare:
    def test_prepare_lays_out_the_job_and_queues_every_chunk(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        job = world.jobs / job_id
        assert world.record(job_id)["chunks_total"] == "3"
        assert {k: v["rows"] for k, v in world.chunks(job_id).items()} == {0: 200, 1: 200, 2: 50}
        for entry in world.chunks(job_id).values():
            jsonschema.validate(entry, CHUNK_SCHEMA)
            assert entry["state"] == "queued"
        assert sorted(p.name for p in (job / "chunks").iterdir()) == ["000", "001", "002"]
        assert (job / "labels-empty").is_dir() and not list((job / "labels-empty").iterdir())
        assert (job / "input" / "schema_mapping.csv").is_file()

    def test_the_benchmark_files_are_byte_identical_in_every_chunk_of_a_real_prepare(self, world):
        job_id = world.make_job(rows=450)
        tasks.prepare(job_id)
        job = world.jobs / job_id
        for k in range(3):
            for name in ("forbes", "dbpedia", "fullcontact"):
                chunk = job / "chunks" / f"{k:03d}" / "normalized" / f"{name}.csv"
                assert chunk.read_bytes() == (job / "normalized" / f"{name}.csv").read_bytes()

    def test_upload_ids_are_prefixed_and_unmapped_columns_dropped(self, world):
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        with (world.jobs / job_id / "input" / "data" / "acme_list.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        assert [r["Company ID"] for r in rows] == [f"acme_list:R0000{i}" for i in range(5)]
        assert "Extra" not in rows[0]
        assert {p.name for p in (world.jobs / job_id / "input" / "data").iterdir()} >= {
            "forbes.csv",
            "forbes_metadata.json",
            "acme_list.csv",
        }

    def test_a_replaced_benchmark_row_set_never_reaches_the_mapping_twice(self, world):
        job_id = world.make_job(rows=5)
        tasks.prepare(job_id)
        with (world.jobs / job_id / "input" / "schema_mapping.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        assert [r["source_dataset"] for r in rows].count("acme_list") == 3
        assert all(r["notes"] == "confirmed" for r in rows if r["source_dataset"] == "acme_list")

    def test_matching_runs_only_after_chunks_total_and_the_stage_are_written(self, world, monkeypatch):
        job_id = world.make_job(rows=450)
        seen = []
        real = tasks.enqueue_chunk

        def spy(ctx, job, k):
            seen.append(
                (
                    world.record(job_id).get("chunks_total"),
                    world.record(job_id)["stage"],
                    len(world.chunks(job_id)),
                )
            )
            real(ctx, job, k)

        monkeypatch.setattr(tasks, "enqueue_chunk", spy)
        tasks.prepare(job_id)
        assert seen == [("3", "matching", 3)] * 3
