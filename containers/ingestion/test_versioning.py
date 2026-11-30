"""Offline tests for sources.json and manifest.json. Run with `scripts/check.sh ingestion` from the repo root."""

import hashlib
import json
from pathlib import Path

import pytest

import versioning

REPO = Path(__file__).resolve().parents[2]
BASE_INPUT = REPO / "data/raw/madi/use cases/companies/base/input"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def data_dir(tmp_path):
    """A tiny data/ folder laid out like the real one, with one source "example"."""
    data = tmp_path / "data"
    input_dir = data / "raw/madi/use cases/companies/base/input"
    (input_dir / "schemamatching").mkdir(parents=True)
    (input_dir / "data").mkdir()
    (data / "normalized").mkdir()
    (data / "raw/madi/SOURCE.md").write_text(f"Pinned to `{COMMIT}` ([link](https://x/tree/{COMMIT})).\n")
    schema = {"properties": {"id": {}, "country": {"x-pydi-taxonomy": "input/schemamatching/countries.csv"}}}
    (input_dir / "schemamatching/target_schema.json").write_text(json.dumps(schema))
    (input_dir / "schemamatching/countries.csv").write_text("Country Name\nGermany\n")
    (input_dir / "data/example.csv").write_text("uri,company\nexample:1,Example AG\n")
    (input_dir / "data/example_metadata.json").write_text(
        json.dumps({"datePublished": "2016-06-09", "temporalCoverage": "2013-01-01/2013-12-31"})
    )
    (data / "normalized/schema_mapping.csv").write_text("source_dataset,source_column\nexample,uri\n")
    (data / "normalized/example.csv").write_text("record_id,source,name\nexample:1,example,Example\n")
    return data, input_dir, schema


def run(data_dir, mapping_cached=True):
    data, input_dir, schema = data_dir
    versioning.write_versioning(
        data_dir=data,
        input_dir=input_dir,
        sources_dir=input_dir / "data",
        output_dir=data / "normalized",
        mapping_path=data / "normalized/schema_mapping.csv",
        mapping_cached=mapping_cached,
        gemini_model="gemini-test",
        target_schema=schema,
        source_names=["example"],
    )
    return data / "normalized/sources.json", data / "normalized/manifest.json"


def test_sources_json_matches_fusion_format(data_dir):
    sources_path, _ = run(data_dir)
    assert json.loads(sources_path.read_text()) == {
        "example": {
            "date_published": "2016-06-09",
            "coverage_start": "2013-01-01",
            "coverage_end": "2013-12-31",
            "trust": None,
        }
    }


def test_manifest_records_versions_and_every_file(data_dir):
    sources_path, manifest_path = run(data_dir)
    manifest = json.loads(manifest_path.read_text())
    base = "data/raw/madi/use cases/companies/base/input"
    assert manifest["container"] == "ingestion"
    assert manifest["madi_commit"] == COMMIT
    assert manifest["schema_mapping"] == {"status": "cached", "model": None}
    assert sorted(manifest["inputs"]) == sorted(
        [
            "data/raw/madi/SOURCE.md",
            f"{base}/schemamatching/target_schema.json",
            f"{base}/schemamatching/countries.csv",
            f"{base}/data/example.csv",
            f"{base}/data/example_metadata.json",
            "data/normalized/schema_mapping.csv",
        ]
    )
    assert sorted(manifest["outputs"]) == ["data/normalized/example.csv", "data/normalized/sources.json"]
    expected = hashlib.sha256(sources_path.read_bytes()).hexdigest()
    assert manifest["outputs"]["data/normalized/sources.json"] == expected


def test_generated_mapping_is_an_output(data_dir):
    _, manifest_path = run(data_dir, mapping_cached=False)
    manifest = json.loads(manifest_path.read_text())
    assert manifest["schema_mapping"] == {"status": "generated", "model": "gemini-test"}
    assert "data/normalized/schema_mapping.csv" in manifest["outputs"]
    assert "data/normalized/schema_mapping.csv" not in manifest["inputs"]


def test_cached_mapping_keeps_the_model_that_generated_it(data_dir):
    run(data_dir, mapping_cached=False)
    _, manifest_path = run(data_dir, mapping_cached=True)
    assert json.loads(manifest_path.read_text())["schema_mapping"] == {
        "status": "cached",
        "model": "gemini-test",
    }


@pytest.mark.parametrize(
    "previous",
    [
        '"not an object"',
        '{"inputs": null, "schema_mapping": null}',
        '{"inputs": [], "outputs": "x"}',
        "{oops",
    ],
)
def test_malformed_previous_manifest_counts_as_no_record(data_dir, previous):
    (data_dir[0] / "normalized/manifest.json").write_text(previous)
    _, manifest_path = run(data_dir, mapping_cached=True)
    assert json.loads(manifest_path.read_text())["schema_mapping"] == {"status": "cached", "model": None}


@pytest.mark.parametrize("schema_mapping", [None, "gemini", {"model": {"name": "gemini"}}])
def test_malformed_recorded_model_is_dropped(data_dir, schema_mapping):
    """The mapping's digest matches, so only the schema_mapping checks keep the bad value out."""
    _, manifest_path = run(data_dir, mapping_cached=False)
    manifest = json.loads(manifest_path.read_text())
    manifest["schema_mapping"] = schema_mapping
    manifest_path.write_text(json.dumps(manifest))
    run(data_dir, mapping_cached=True)
    assert json.loads(manifest_path.read_text())["schema_mapping"] == {"status": "cached", "model": None}


def test_changed_cached_mapping_has_no_recorded_model(data_dir):
    run(data_dir, mapping_cached=False)
    (data_dir[0] / "normalized/schema_mapping.csv").write_text("source_dataset,source_column\nexample,id\n")
    _, manifest_path = run(data_dir, mapping_cached=True)
    assert json.loads(manifest_path.read_text())["schema_mapping"] == {"status": "cached", "model": None}


def test_rerun_on_same_inputs_is_byte_identical(data_dir):
    first = [path.read_bytes() for path in run(data_dir)]
    second = [path.read_bytes() for path in run(data_dir)]
    assert first == second
    assert b"\r\n" not in first[1]


def test_changed_output_changes_manifest(data_dir):
    _, manifest_path = run(data_dir)
    before = manifest_path.read_bytes()
    (data_dir[0] / "normalized/example.csv").write_text("record_id,source,name\nexample:1,example,Other\n")
    run(data_dir)
    assert manifest_path.read_bytes() != before


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"datePublished": "2016-06-09"}, ("2016-06-09", None, None)),
        ({"temporalCoverage": "2014-01-01"}, (None, "2014-01-01", "2014-01-01")),
        ({"temporalCoverage": "2012-01-01/.."}, (None, "2012-01-01", None)),
    ],
)
def test_missing_metadata_fields_are_null(tmp_path, metadata, expected):
    path = tmp_path / "x_metadata.json"
    path.write_text(json.dumps(metadata))
    details = versioning.source_details(path)
    assert (details["date_published"], details["coverage_start"], details["coverage_end"]) == expected
    assert details["trust"] is None


def test_missing_metadata_file_gives_nulls(tmp_path):
    assert set(versioning.source_details(tmp_path / "none_metadata.json").values()) == {None}


@pytest.mark.parametrize("coverage", ["2013/2014/2015", "2013-13-01/2014-01-01", "2013"])
def test_malformed_coverage_is_rejected(tmp_path, coverage):
    path = tmp_path / "x_metadata.json"
    path.write_text(json.dumps({"temporalCoverage": coverage}))
    with pytest.raises(ValueError, match="temporalCoverage"):
        versioning.source_details(path)


def test_source_md_must_name_one_commit(data_dir):
    data, input_dir, _ = data_dir
    (data / "raw/madi/SOURCE.md").write_text(f"{COMMIT} and {'f' * 40}\n")
    with pytest.raises(ValueError, match="found 2"):
        versioning.madi_commit(input_dir)


def test_pydi_must_be_pinned_to_a_commit(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nversion = "0.1.0"\ndependencies = ["uma-pydi @ git+https://x/PyDI.git@main"]\n'
    )
    with pytest.raises(ValueError, match="pinned to a full commit"):
        versioning.project_versions(path)


def test_pins_come_from_the_repo():
    """The real pins: PyDI from pyproject.toml, MaDI-Bench from data/raw/madi/SOURCE.md (team guide, section 8)."""
    _, pydi = versioning.project_versions()
    assert f"PyDI.git@{pydi}" in versioning.PYPROJECT_PATH.read_text(encoding="utf-8")
    assert versioning.madi_commit(BASE_INPUT) == (
        "062058d09c8abd97026e6d4e9908b433753f58d3",
        REPO / "data/raw/madi/SOURCE.md",
    )


def test_real_metadata_gives_the_agreed_source_dates():
    """Same values as fusion's fixture docs/shared_formats/examples/sources.json (team guide, section 5.2)."""
    details = {
        name: versioning.source_details(BASE_INPUT / f"data/{name}_metadata.json")
        for name in ("forbes", "dbpedia", "fullcontact")
    }
    assert details == {
        "forbes": {
            "date_published": "2016-06-09",
            "coverage_start": "2013-01-01",
            "coverage_end": "2013-12-31",
            "trust": None,
        },
        "dbpedia": {
            "date_published": "2016-06-09",
            "coverage_start": "2012-01-01",
            "coverage_end": "2014-04-30",
            "trust": None,
        },
        "fullcontact": {
            "date_published": "2016-06-09",
            "coverage_start": "2014-01-01",
            "coverage_end": "2014-06-01",
            "trust": None,
        },
    }


def test_committed_manifest_matches_committed_files():
    """Catch normalized CSVs or raw inputs committed without rerunning `scripts/pipeline.sh ingest`."""
    manifest = json.loads((REPO / "data/normalized/manifest.json").read_text(encoding="utf-8"))
    stale = [
        path
        for path, digest in {**manifest["inputs"], **manifest["outputs"]}.items()
        if versioning.sha256(REPO / path) != digest
    ]
    assert not stale, (
        f"data/normalized/manifest.json is stale for {stale}; run `scripts/pipeline.sh ingest` and commit data/normalized"
    )
    assert (manifest["code_version"], manifest["pydi_commit"]) == versioning.project_versions()

    # A new source or normalized CSV committed without rerunning ingestion is missing from the manifest
    def csvs(folder: Path) -> set[str]:
        return {path.relative_to(REPO).as_posix() for path in folder.glob("*.csv")}

    recorded = {path for path in {**manifest["inputs"], **manifest["outputs"]} if path.endswith(".csv")}
    unrecorded = (csvs(REPO / "data/normalized") | csvs(BASE_INPUT / "data")) - recorded
    assert not unrecorded, (
        f"{sorted(unrecorded)} are not in data/normalized/manifest.json; run `scripts/pipeline.sh ingest`"
    )
