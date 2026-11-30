"""Offline ingestion tests. Run with `scripts/check.sh ingestion` from the repo root."""

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import cli


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Deutsche Börse AG", "Deutsche Börse"),
        ("CIT Group Inc (DEL)", "CIT Group"),
        ("Volkswagen Group", "Volkswagen Group"),
        ("Gannett Co., Inc.", "Gannett"),
        ("China Coal Energy Co., Ltd.", "China Coal Energy"),
        ("Ford Motor Company", "Ford Motor Company"),
        ("Atlantia (company)", "Atlantia"),
        ("Fannie Mae (Fannie Mae)", "Fannie Mae (Fannie Mae)"),
        ("AG Barr", "AG Barr"),
        ("AG", "AG"),
        ("Thomas Swan & Co. Ltd.", "Thomas Swan & Co."),
        ("Forbes & Co Ltd", "Forbes & Co"),
        ("Haji Husein Alireza & Co. Ltd.", "Haji Husein Alireza & Co."),
        ("Example &  co. LIMITED", "Example &  co."),
        ("Example & Co.", "Example & Co."),
    ],
)
def test_strip_legal_suffix(raw, expected):
    assert cli.strip_legal_suffix(raw) == expected


def test_missing_name_stays_missing():
    assert pd.isna(cli.strip_legal_suffix(np.nan))


@pytest.fixture
def cached_mapping(tmp_path, monkeypatch):
    path = tmp_path / "schema_mapping.csv"
    mapping = pd.DataFrame(
        [
            ("example", "uri", "target_schema", "id"),
            ("example", "company", "target_schema", "name"),
        ],
        columns=["source_dataset", "source_column", "target_dataset", "target_column"],
    )
    mapping.to_csv(path, index=False)
    monkeypatch.setattr(cli, "MAPPING_PATH", path)
    target = pd.DataFrame(columns=["id", "name"])
    target.attrs["dataset_name"] = "target_schema"
    sources = {"example": pd.DataFrame({"uri": ["example:1"], "company": ["Example"]})}
    sources["example"].attrs["dataset_name"] = "example"
    return sources, target, mapping, path


def test_compatible_cache_translates_and_writes_without_gemini(cached_mapping, tmp_path, monkeypatch):
    sources, target, expected_mapping, _ = cached_mapping
    mapping = cli.match_schemas(sources, {}, target)
    pd.testing.assert_frame_equal(mapping, expected_mapping)
    translated = cli.translate_sources(sources, mapping, target)
    monkeypatch.setattr(cli, "OUTPUT_DIR", tmp_path / "normalized")
    cli.write_sources(translated)
    written = pd.read_csv(cli.OUTPUT_DIR / "example.csv")
    assert written.columns.tolist() == ["record_id", "source", "name"]
    assert written.to_dict("records") == [{"record_id": "example:1", "source": "example", "name": "Example"}]


def test_stale_cache_rejected_when_input_columns_change(cached_mapping):
    sources, target, _, _ = cached_mapping
    sources["example"] = sources["example"].rename(columns={"company": "nm"})
    with pytest.raises(ValueError, match="missing source column 'company'"):
        cli.match_schemas(sources, {}, target)


def test_a_confirmed_mapping_needs_no_gemini_call(cached_mapping, monkeypatch, tmp_path):
    sources, target, _, path = cached_mapping
    monkeypatch.setattr(cli, "gemini_matcher", lambda *_: pytest.fail("Gemini was called"))
    mapping = cli.match_schemas(sources, {}, target, output_dir=tmp_path / "out")
    assert mapping.attrs["gemini_sources"] == []
    assert (tmp_path / "out/schema_mapping.csv").read_text() == path.read_text()


def test_a_source_the_mapping_does_not_cover_goes_to_gemini(cached_mapping, monkeypatch, tmp_path):
    sources, target, _, path = cached_mapping
    sources["new_source"] = sources["example"].copy()
    sources["new_source"].attrs["dataset_name"] = "new_source"
    asked = []

    class FakeMatcher:
        def match(self, df, df_target):
            asked.append(df.attrs["dataset_name"])
            return pd.DataFrame(
                [
                    ("new_source", "uri", "target_schema", "id"),
                    ("new_source", "company", "target_schema", "name"),
                ],
                columns=["source_dataset", "source_column", "target_dataset", "target_column"],
            )

    monkeypatch.setattr(cli, "gemini_matcher", lambda *_: FakeMatcher())
    before = path.read_text()
    mapping = cli.match_schemas(sources, {}, target, output_dir=tmp_path / "out")
    assert asked == ["new_source"]
    assert set(mapping["source_dataset"]) == {"example", "new_source"}
    assert mapping.attrs["gemini_sources"] == ["new_source"]
    assert len(pd.read_csv(tmp_path / "out/schema_mapping.csv")) == 4
    assert path.read_text() == before  # the confirmed mapping it started from is left as it was


def test_the_default_saved_mapping_is_never_rewritten(cached_mapping, monkeypatch):
    sources, target, _, path = cached_mapping
    monkeypatch.setattr(cli, "gemini_matcher", lambda *_: pytest.fail("Gemini was called"))
    before = path.stat().st_mtime_ns
    mapping = cli.match_schemas(sources, {}, target, output_dir=path.parent)
    assert mapping.attrs["gemini_sources"] == []
    assert path.stat().st_mtime_ns == before


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("missing_column", "missing mapping columns"),
        ("missing_id", "no mapping to the required id"),
        ("unknown_source", "unknown source dataset"),
        ("unknown_target_dataset", "unknown target dataset"),
        ("unknown_target", "unknown target column"),
        ("duplicate_id", "duplicate target_column"),
    ],
)
def test_invalid_cache_fails_before_translation(cached_mapping, change, message):
    sources, target, mapping, path = cached_mapping
    if change == "missing_column":
        mapping = mapping.drop(columns="source_column")
    elif change == "missing_id":
        mapping = mapping.iloc[1:]
    elif change == "unknown_source":
        mapping.loc[0, "source_dataset"] = "other"
    elif change == "unknown_target_dataset":
        mapping.loc[0, "target_dataset"] = "other"
    elif change == "unknown_target":
        mapping.loc[1, "target_column"] = "typo"
    elif change == "duplicate_id":
        mapping.loc[1, "target_column"] = "id"
    mapping.to_csv(path, index=False)
    with pytest.raises(ValueError, match=message):
        cli.match_schemas(sources, {}, target)


def test_committed_mapping_matches_base_but_rejects_hard(monkeypatch):
    """Guard the actual shared cache against the difficulty-switch regression."""
    data = Path(__file__).resolve().parents[2] / "data"
    monkeypatch.setattr(cli, "MAPPING_PATH", data / "normalized/schema_mapping.csv")
    companies = data / "raw/madi/use cases/companies"
    for difficulty in ("base", "hard"):
        input_dir = companies / difficulty / "input"
        monkeypatch.setattr(cli, "INPUT_DIR", input_dir)
        schema, _, target = cli.load_schema()
        sources = {p.stem: pd.read_csv(p, nrows=0) for p in (input_dir / "data").glob("*.csv")}
        if difficulty == "base":
            assert not cli.match_schemas(sources, schema, target).empty
        else:
            with pytest.raises(ValueError, match="missing source column"):
                cli.match_schemas(sources, schema, target)


REPO_DATA = Path(__file__).resolve().parents[2] / "data"
BASE_INPUT = Path("madi/use cases/companies/base/input")


def test_defaults_are_todays_paths():
    args = cli.parse_args([])
    assert (args.input_dir, args.data_dir, args.mapping, args.output_dir) == (
        cli.INPUT_DIR,
        cli.INPUT_DIR / "data",
        cli.MAPPING_PATH,
        cli.OUTPUT_DIR,
    )


def test_main_reads_and_writes_the_given_folders(tmp_path):
    # The benchmark's schema in one folder, as on the bucket's bench/; the sources and mapping in a work folder
    bench_input = tmp_path / BASE_INPUT
    shutil.copytree(REPO_DATA / "raw" / BASE_INPUT / "schemamatching", bench_input / "schemamatching")
    shutil.copy(REPO_DATA / "raw/madi/SOURCE.md", tmp_path / "madi/SOURCE.md")
    work = tmp_path / "work"
    (work / "input/data").mkdir(parents=True)
    (work / "input/data/example.csv").write_text("uri,company\nexample:1,Example Inc.\n")
    pd.DataFrame(
        [("example", "uri", "target_schema", "id"), ("example", "company", "target_schema", "name")],
        columns=["source_dataset", "source_column", "target_dataset", "target_column"],
    ).to_csv(work / "input/schema_mapping.csv", index=False)

    cli.main(
        [
            "--input-dir",
            str(bench_input),
            "--data-dir",
            str(work / "input/data"),
            "--mapping",
            str(work / "input/schema_mapping.csv"),
            "--output-dir",
            str(work / "normalized"),
        ]
    )

    written = pd.read_csv(work / "normalized/example.csv")
    assert written.to_dict("records") == [{"record_id": "example:1", "source": "example", "name": "Example"}]
    manifest = json.loads((work / "normalized/manifest.json").read_text())
    assert all(key.startswith("data/") for key in manifest["inputs"])


def test_relative_and_absolute_folders_can_be_mixed(tmp_path, monkeypatch):
    bench_input = tmp_path / BASE_INPUT
    shutil.copytree(REPO_DATA / "raw" / BASE_INPUT / "schemamatching", bench_input / "schemamatching")
    shutil.copy(REPO_DATA / "raw/madi/SOURCE.md", tmp_path / "madi/SOURCE.md")
    (tmp_path / "work/input/data").mkdir(parents=True)
    (tmp_path / "work/input/data/example.csv").write_text("uri,company\nexample:1,Example Inc.\n")
    pd.DataFrame(
        [("example", "uri", "target_schema", "id"), ("example", "company", "target_schema", "name")],
        columns=["source_dataset", "source_column", "target_dataset", "target_column"],
    ).to_csv(tmp_path / "work/input/schema_mapping.csv", index=False)
    monkeypatch.chdir(tmp_path / "work")
    cli.main(
        [
            "--input-dir",
            str(bench_input),
            "--data-dir",
            "input/data",
            "--mapping",
            "input/schema_mapping.csv",
            "--output-dir",
            "normalized",
        ]
    )
    assert (tmp_path / "work/normalized/example.csv").is_file()
