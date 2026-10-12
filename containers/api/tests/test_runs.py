"""Tests for run loading: confidence, provenance parsing, and the repository cache."""

import os
from pathlib import Path

import pytest

from conftest import FUSED, SCHEMA, write_run
from trustmerge_api.runs import (
    CONFIDENCE_AGREEMENT,
    CONFIDENCE_MODEL,
    InvalidRun,
    RunNotFound,
    RunRepository,
    agreement_confidence,
    entity_key_for,
    load_run,
)
from trustmerge_api.schema import load_target_schema

ATTRS = load_target_schema(SCHEMA)


def _cell(run, cluster, attr):
    return run.cells[f"{entity_key_for(cluster)}.{attr}"]


class TestAgreementConfidence:
    def test_values(self):
        assert agreement_confidence(1, 1) == pytest.approx(2 / 3)
        assert agreement_confidence(2, 2) == pytest.approx(0.75)
        assert agreement_confidence(3, 3) == pytest.approx(0.8)
        assert agreement_confidence(1, 2) == pytest.approx(0.5)
        assert agreement_confidence(0, 3) == pytest.approx(0.2)


class TestLoadRun:
    def test_confidence_per_cell(self, runs_dir):
        run = load_run(runs_dir / "tiny", ATTRS)
        expected = {
            ("c1", "name"): 0.75,
            ("c1", "founded"): 0.5,
            ("c1", "country"): 0.8,
            ("c1", "city"): 0.6667,
            ("c1", "industry"): 0.5,
            ("c1", "assets"): 0.75,
            ("c1", "revenue"): 0.5,
            ("c1", "keypeople"): None,
            ("c2", "founded"): 0.0,
            ("c2", "country"): 0.5,
            ("c2", "city"): None,
        }
        for (cluster, attr), conf in expected.items():
            assert _cell(run, cluster, attr).confidence == conf, (cluster, attr)

    def test_support_counts_only_agreeing_sources(self, runs_dir):
        cell = _cell(load_run(runs_dir / "tiny", ATTRS), "c1", "founded")
        assert (cell.support, cell.n_sources) == (1, 2)

    def test_metadata_sources_and_attributes(self, runs_dir):
        run = load_run(runs_dir / "tiny", ATTRS)
        assert run.meta["method"] == "Tiny test run"
        assert run.scores == {"validation": {"overall_accuracy_all_gold": 0.5}}
        assert run.attributes == [
            "name",
            "founded",
            "country",
            "city",
            "industry",
            "assets",
            "revenue",
            "keypeople",
        ]
        assert run.source_counts == {"dbpedia": 2, "forbes": 2, "fullcontact": 1}
        assert len(run.cells) == 16
        assert run.confidence_source == CONFIDENCE_AGREEMENT
        assert [e.name for e in run.entities] == ["Acme", "Globex"]
        assert run.entities[0].record_ids == ["r1", "r2", "r3"]

    def test_model_scores_replace_agreement(self, tmp_path):
        cands = (
            "cluster_id,attribute,record_id,source,value,score\n"
            "c1,revenue,r1,forbes,500000000,0.9\n"
            "c1,revenue,r2,dbpedia,600000000,0.2\n"
        )
        run = load_run(write_run(tmp_path, candidates=cands), ATTRS)
        cell = _cell(run, "c1", "revenue")
        # fused 5e8 agrees with r1 only, so confidence is r1's score
        assert cell.confidence == 0.9
        assert cell.confidence_source == CONFIDENCE_MODEL
        assert run.confidence_source == CONFIDENCE_MODEL

    def test_model_score_zero_when_no_candidate_agrees(self, tmp_path):
        cands = "cluster_id,attribute,record_id,source,value,score\nc1,revenue,r2,dbpedia,600000000,0.7\n"
        assert (
            _cell(load_run(write_run(tmp_path, candidates=cands), ATTRS), "c1", "revenue").confidence == 0.0
        )

    def test_fusion_sources_column_gives_members_without_candidates(self, tmp_path):
        fused = "_id,name,_fusion_sources\nc9,Initech,\"['http://forbes/initech', 'fullcontact_7']\"\n"
        run = load_run(write_run(tmp_path, fused=fused, candidates=None), ATTRS)
        assert run.entities[0].record_ids == ["fullcontact_7", "http://forbes/initech"]
        # no candidates and a fused name: 0 of 0 agree -> 0.5; missing attributes stay unresolved
        assert _cell(run, "c9", "name").confidence == 0.5
        assert _cell(run, "c9", "revenue").confidence is None

    def test_missing_fused_file_or_id_column_is_invalid(self, tmp_path):
        (tmp_path / "empty").mkdir()
        with pytest.raises(InvalidRun):
            load_run(tmp_path / "empty", ATTRS)
        with pytest.raises(InvalidRun):
            load_run(write_run(tmp_path, "noid", fused="name\nAcme\n", candidates=None), ATTRS)

    def test_candidates_missing_columns_is_invalid(self, tmp_path):
        with pytest.raises(InvalidRun, match="record_id"):
            load_run(write_run(tmp_path, candidates="cluster_id,attribute,source,value\n"), ATTRS)


class TestRunRepository:
    def test_real_run_overrides_sample_with_same_id(self, tmp_path):
        write_run(tmp_path / "sample", "demo", fused="_id,name\ns1,Sample Co\n", candidates=None)
        write_run(tmp_path / "real", "demo", fused="_id,name\nr1,Real Co\n", candidates=None)
        repo = RunRepository(tmp_path / "real", tmp_path / "sample", ATTRS)
        run = repo.get("demo")
        assert run.entities[0].name == "Real Co"
        assert run.is_sample is False

    @pytest.mark.parametrize("bad", ["../etc", "a/b", "", ".hidden", "missing"])
    def test_unknown_or_unsafe_ids(self, runs_dir, bad):
        with pytest.raises(RunNotFound):
            RunRepository(runs_dir, None, ATTRS).get(bad)

    def test_reloads_when_files_change(self, runs_dir):
        repo = RunRepository(runs_dir, None, ATTRS)
        assert repo.get("tiny") is repo.get("tiny")  # cached
        fused = runs_dir / "tiny" / "fused.csv"
        fused.write_text(FUSED.replace("Acme", "Acme Renamed"))
        stat = fused.stat()
        os.utime(fused, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        assert repo.get("tiny").entities[0].name == "Acme Renamed"

    def test_missing_dirs_list_nothing(self, tmp_path: Path):
        assert RunRepository(tmp_path / "nope", None, ATTRS).list_ids() == []


class TestSourceCounting:
    def test_two_records_from_one_source_count_once(self, tmp_path):
        cands = (
            "cluster_id,attribute,record_id,source,value\n"
            "c1,city,d1,dbpedia,Boston\n"
            "c1,city,d2,dbpedia,Boston\n"
        )
        cell = _cell(load_run(write_run(tmp_path, candidates=cands), ATTRS), "c1", "city")
        # one source agrees out of one source: (1 + 1) / (1 + 2), not (2 + 1) / (2 + 2)
        assert (cell.support, cell.n_sources, cell.confidence) == (1, 1, 0.6667)


class TestInvalidRunFiles:
    @pytest.mark.parametrize(
        "name,content,message",
        [
            ("run.json", '{"method": "trunc', "not valid JSON"),
            ("run.json", "[1, 2]", "JSON object"),
            ("scores.json", '{"test": 0.6}', "each split"),
            ("membership.csv", "record_id,cluster_id\nr1,c1\n", "source"),
        ],
    )
    def test_bad_side_files(self, tmp_path, name, content, message):
        with pytest.raises(InvalidRun, match=message):
            load_run(write_run(tmp_path, extra={name: content}), ATTRS)

    def test_duplicate_ids(self, tmp_path):
        with pytest.raises(InvalidRun, match="duplicate"):
            load_run(write_run(tmp_path, fused="_id,name\nc1,A\nc1,B\n", candidates=None), ATTRS)
