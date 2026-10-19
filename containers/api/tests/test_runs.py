"""Tests for run loading: confidence, provenance parsing, and the repository cache."""

import json
import os
from pathlib import Path

import pandas as pd
import pytest

from conftest import FUSED, FUSION_RUN, SCHEMA, edit_decisions, write_run
from trustmerge_api.runs import (
    CONFIDENCE_AGREEMENT,
    CONFIDENCE_MODEL,
    EngineThreshold,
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


class TestFusionRun:
    """A run folder as the fusion container writes it (fixture described in conftest)."""

    def test_confidence_and_support_come_from_the_engine(self, fusion_run):
        run = load_run(fusion_run, ATTRS)
        # (confidence, agreeing sources, sources with a value); the API's own formula would give
        # (1 + 1) / (3 + 2) = 0.4 for c_acme name
        expected = {
            ("c_acme", "name"): (0.3333, 1, 3),
            ("c_acme", "founded"): (0.5, 1, 2),
            ("c_acme", "country"): (1.0, 3, 3),
            ("c_acme", "keypeople"): (1.0, 1, 1),
            ("c_vw", "name"): (0.6667, 2, 3),
            ("c_vw", "assets"): (0.5, 1, 2),
        }
        for (cluster, attr), want in expected.items():
            cell = _cell(run, cluster, attr)
            assert (cell.confidence, cell.support, cell.n_sources) == want, (cluster, attr)
            assert cell.confidence_source == CONFIDENCE_AGREEMENT
        assert run.confidence_source == CONFIDENCE_AGREEMENT

    def test_candidates_keep_the_source_of_each_record(self, fusion_run):
        run = load_run(fusion_run, ATTRS)
        cands = {(c.record_id, c.source, c.value) for c in _cell(run, "c_vw", "name").candidates}
        assert cands == {
            ("http://dbpedia.org/resource/Volkswagen_Group", "dbpedia", "Volkswagen Group"),
            ("http://www.forbes.com/companies/volkswagen-group/", "forbes", "Volkswagen Group"),
            ("fullcontact_802", "fullcontact", "Volkswagen"),
        }
        assert run.entities[1].sources == ["dbpedia", "forbes", "fullcontact"]
        assert run.source_counts == {"dbpedia": 2, "forbes": 2, "fullcontact": 2}

    def test_unicode_line_separators_stay_inside_one_decision(self, fusion_run):
        # The fusion container writes UTF-8 JSON, which leaves U+2028 and U+0085 unescaped.
        edit_decisions(fusion_run, lambda d: {**d, "reason": "two\u2028lines\x85"})
        assert _cell(load_run(fusion_run, ATTRS), "c_acme", "name").confidence == 0.3333

    def test_confidence_is_compared_as_the_engine_wrote_it(self, fusion_run):
        # Rounding 0.99996 to 1.0 would auto-accept a value the engine sent to review.
        def nearly_unanimous(d: dict) -> dict:
            if (d["cluster_id"], d["attribute"]) != ("c_acme", "country"):
                return d
            return {**d, "confidence": 0.99996, "decision": "review"}

        edit_decisions(fusion_run, nearly_unanimous)
        assert _cell(load_run(fusion_run, ATTRS), "c_acme", "country").confidence == 0.99996

    def test_engine_threshold_and_tolerance(self, fusion_run, runs_dir):
        assert load_run(fusion_run, ATTRS).engine == EngineThreshold(threshold=1.0, tolerance=0.01)
        assert load_run(runs_dir / "tiny", ATTRS).engine is None

    def test_no_threshold_meets_the_tolerance(self, fusion_run):
        edit_decisions(fusion_run, lambda d: {**d, "threshold": None, "decision": "review"})
        assert load_run(fusion_run, ATTRS).engine == EngineThreshold(threshold=None, tolerance=0.01)

    def test_mixed_thresholds_are_invalid(self, fusion_run):
        edit_decisions(fusion_run, lambda d: {**d, "threshold": 0.5} if d["cluster_id"] == "c_vw" else d)
        with pytest.raises(InvalidRun, match="threshold"):
            load_run(fusion_run, ATTRS)

    def test_calibrated_confidence_counts_as_model(self, fusion_run):
        edit_decisions(fusion_run, lambda d: {**d, "confidence_type": "calibrated"})
        run = load_run(fusion_run, ATTRS)
        assert _cell(run, "c_acme", "name").confidence_source == CONFIDENCE_MODEL
        assert run.confidence_source == CONFIDENCE_MODEL

    def test_metadata_from_manifest(self, fusion_run):
        run = load_run(fusion_run, ATTRS)
        assert run.meta["method"] == "Fusion engine: tuned rules"
        assert run.meta["description"] == "Pipeline clusters, no gold split."
        assert run.meta["created_at"] == "2026-10-13T23:39:30+00:00"
        assert run.scores is None  # no gold, so no benchmark scores

    def test_benchmark_scores_from_metrics(self, fusion_run):
        metrics = json.loads((fusion_run / "metrics.json").read_text())
        metrics.update(split="validation", official={"overall_accuracy_all_gold": 0.61, "n_gold": 100})
        (fusion_run / "metrics.json").write_text(json.dumps(metrics))
        manifest = json.loads((fusion_run / "manifest.json").read_text())
        (fusion_run / "manifest.json").write_text(json.dumps({**manifest, "split": "validation"}))
        run = load_run(fusion_run, ATTRS)
        assert run.scores == {"validation": {"overall_accuracy_all_gold": 0.61, "n_gold": 100}}
        assert run.meta["description"] == "Pipeline clusters, validation split."

    @pytest.mark.parametrize(
        "name,content,message",
        [
            ("fusion_decisions.jsonl", '{"cluster_id": "c_acme"\n', "not valid JSON"),
            ("manifest.json", "[]", "JSON object"),
        ],
    )
    def test_bad_fusion_files(self, fusion_run, name, content, message):
        (fusion_run / name).write_text(content)
        with pytest.raises(InvalidRun, match=message):
            load_run(fusion_run, ATTRS)

    @pytest.mark.parametrize(
        "change",
        [
            {"confidence": "n/a"},
            {"confidence": True},
            {"candidates": ["x"]},
            {"candidates": [{"value": "Acme", "sources": "forbes"}]},
            {"supporting_sources": "forbes"},
            {"threshold": [1]},
        ],
    )
    def test_malformed_engine_decisions_are_invalid(self, fusion_run, change):
        edit_decisions(fusion_run, lambda d: {**d, **change})
        with pytest.raises(InvalidRun, match=r"fusion_decisions\.jsonl"):
            load_run(fusion_run, ATTRS)

    def test_engine_decisions_need_threshold_and_tolerance(self, fusion_run):
        edit_decisions(fusion_run, lambda d: {k: v for k, v in d.items() if k != "tolerance"})
        with pytest.raises(InvalidRun, match="tolerance"):
            load_run(fusion_run, ATTRS)

    def test_empty_engine_decisions_are_invalid(self, fusion_run):
        (fusion_run / "fusion_decisions.jsonl").write_text("")
        with pytest.raises(InvalidRun, match="no decisions"):
            load_run(fusion_run, ATTRS)

    def test_fusion_run_needs_candidates(self, fusion_run):
        (fusion_run / "candidates.parquet").unlink()
        with pytest.raises(InvalidRun, match=r"candidates\.parquet"):
            load_run(fusion_run, ATTRS)

    def test_nulls_in_candidates_parquet_are_missing_values(self, fusion_run):
        df = pd.read_parquet(fusion_run / "candidates.parquet")
        df.loc[0, "record_id"] = None  # c_acme name, dbpedia
        df.loc[1, "value"] = None  # c_acme name, forbes
        df.loc[2, "source"] = None  # c_acme name, fullcontact
        df.to_parquet(fusion_run / "candidates.parquet")
        run = load_run(fusion_run, ATTRS)
        cands = [(c.record_id, c.source, c.value) for c in _cell(run, "c_acme", "name").candidates]
        assert cands == [
            ("", "dbpedia", "Acme Corporation"),
            ("http://www.forbes.com/companies/acme/", "forbes", ""),
            ("fullcontact_9", "", "Acme Corp"),
        ]
        assert run.entities[0].record_ids[0] == ""

    def test_blank_fused_value_is_not_auto_accepted(self, fusion_run):
        # The engine is sure of Springfield (1.0), but fused.csv holds no city: the API treats the
        # cell as it treats any blank fused value with candidates, which needs review.
        fused = fusion_run / "fused.csv"
        fused.write_text(fused.read_text().replace("Springfield", ""))
        assert _cell(load_run(fusion_run, ATTRS), "c_acme", "city").confidence == 0.0

    def test_candidates_parquet_missing_columns_is_invalid(self, fusion_run):
        pd.DataFrame({"cluster_id": ["c_acme"], "value": ["Acme"]}).to_parquet(
            fusion_run / "candidates.parquet"
        )
        with pytest.raises(InvalidRun, match="record_id"):
            load_run(fusion_run, ATTRS)


class TestRunRepository:
    def test_real_run_overrides_sample_with_same_id(self, tmp_path):
        write_run(tmp_path / "sample", "demo", fused="_id,name\ns1,Sample Co\n", candidates=None)
        write_run(tmp_path / "real", "demo", fused="_id,name\nr1,Real Co\n", candidates=None)
        repo = RunRepository(tmp_path / "real", tmp_path / "sample", ATTRS)
        run = repo.get("demo")
        assert run.entities[0].name == "Real Co"
        assert run.is_sample is False

    def test_lists_runs_from_every_folder(self, runs_dir, fusion_run):
        repo = RunRepository(runs_dir, None, ATTRS, fusion_dir=fusion_run.parent)
        assert sorted(repo.list_ids()) == [FUSION_RUN, "tiny"]

    def test_fusion_run_is_listed_once_its_manifest_is_written(self, fusion_run):
        # The fusion container writes fused.csv first and manifest.json last.
        repo = RunRepository(None, None, ATTRS, fusion_dir=fusion_run.parent)
        manifest = (fusion_run / "manifest.json").read_text()
        (fusion_run / "manifest.json").unlink()
        assert repo.list_ids() == []
        (fusion_run / "manifest.json").write_text(manifest)
        assert repo.list_ids() == [FUSION_RUN]

    def test_same_run_id_in_two_folders_is_logged(self, runs_dir, fusion_run, caplog):
        write_run(runs_dir, FUSION_RUN, fused="_id,name\nr1,Real Co\n", candidates=None)
        repo = RunRepository(runs_dir, None, ATTRS, fusion_dir=fusion_run.parent)
        with caplog.at_level("WARNING"):
            repo.list_ids()
        assert FUSION_RUN in caplog.text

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

    def test_reloads_when_fusion_decisions_change(self, fusion_run):
        repo = RunRepository(None, None, ATTRS, fusion_dir=fusion_run.parent)
        assert _cell(repo.get(FUSION_RUN), "c_acme", "name").confidence == 0.3333
        edit_decisions(fusion_run, lambda d: {**d, "confidence": 0.9})
        path = fusion_run / "fusion_decisions.jsonl"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        assert _cell(repo.get(FUSION_RUN), "c_acme", "name").confidence == 0.9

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
