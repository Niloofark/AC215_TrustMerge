"""Tests for run loading: confidence, provenance parsing, and the repository cache."""

import os
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import (
    CANDIDATES,
    FUSED,
    MAPPED_CANDIDATES,
    MAPPED_FUSED,
    SCHEMA,
    WEAK_CANDIDATES,
    WEAK_FUSED,
    write_run,
)
from trustmerge_api.main import create_app
from trustmerge_api.review import evidence_for, options_for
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
        assert RunRepository(tmp_path / "nope", None, ATTRS, tmp_path / "also-nope").list_ids() == []

    def test_app_runs_are_listed_and_are_not_samples(self, tmp_path):
        write_run(
            tmp_path / "app",
            "upload-20261130-140509-3f9a1c7e",
            fused="_id,name\na1,App Co\n",
            candidates=None,
        )
        repo = RunRepository(tmp_path / "team", None, ATTRS, tmp_path / "app")
        assert repo.list_ids() == ["upload-20261130-140509-3f9a1c7e"]
        run = repo.get("upload-20261130-140509-3f9a1c7e")
        assert (run.entities[0].name, run.is_sample) == ("App Co", False)

    def test_a_team_run_with_the_same_id_wins_over_an_app_run(self, tmp_path):
        write_run(tmp_path / "app", "demo", fused="_id,name\na1,App Co\n", candidates=None)
        write_run(tmp_path / "team", "demo", fused="_id,name\nt1,Team Co\n", candidates=None)
        repo = RunRepository(tmp_path / "team", None, ATTRS, tmp_path / "app")
        assert repo.get("demo").entities[0].name == "Team Co"
        assert repo.list_ids() == ["demo"]

    def test_an_app_run_wins_over_a_sample_with_the_same_id(self, tmp_path):
        write_run(tmp_path / "sample", "demo", fused="_id,name\ns1,Sample Co\n", candidates=None)
        write_run(tmp_path / "app", "demo", fused="_id,name\na1,App Co\n", candidates=None)
        repo = RunRepository(tmp_path / "team", tmp_path / "sample", ATTRS, tmp_path / "app")
        run = repo.get("demo")
        assert (run.entities[0].name, run.is_sample) == ("App Co", False)

    def test_all_three_folders_are_read_and_a_missing_one_is_fine(self, tmp_path):
        write_run(tmp_path / "sample", "s", fused="_id,name\ns1,S\n", candidates=None)
        write_run(tmp_path / "app", "a", fused="_id,name\na1,A\n", candidates=None)
        write_run(tmp_path / "team", "t", fused="_id,name\nt1,T\n", candidates=None)
        assert RunRepository(tmp_path / "team", tmp_path / "sample", ATTRS, tmp_path / "app").list_ids() == [
            "s",
            "a",
            "t",
        ]
        assert RunRepository(
            tmp_path / "team", tmp_path / "sample", ATTRS, tmp_path / "missing"
        ).list_ids() == ["s", "t"]

    def test_a_folder_the_worker_is_still_writing_is_not_a_run(self, tmp_path):
        write_run(tmp_path / "app", ".tmp-upload-1", fused="_id,name\na1,A\n", candidates=None)
        (tmp_path / "app" / "upload-2").mkdir()  # no fused.csv yet
        assert RunRepository(tmp_path / "team", None, ATTRS, tmp_path / "app").list_ids() == []

    def test_the_app_lists_and_opens_an_app_run(self, tmp_path, settings):
        write_run(tmp_path / "app", "upload-1", fused="_id,name\na1,App Co\n", candidates=None)
        client = TestClient(create_app(replace(settings, app_runs_dir=tmp_path / "app")))
        listed = {r["run_id"]: r for r in client.get("/api/runs").json()}
        assert listed["upload-1"]["is_sample"] is False and "tiny" in listed
        assert client.get("/api/runs/upload-1").json()["n_entities"] == 1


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


class TestFusionValue:
    """candidates.csv may carry `fusion_value`: the value fusion compared, where `value` is the source's own
    label (a weak industry label, which must not count as agreement). The model's score for a candidate counts
    where `fusion_value` agrees with the fused value; support and agreement confidence compare `value`."""

    @pytest.fixture
    def mapped(self, tmp_path):
        return load_run(write_run(tmp_path, fused=MAPPED_FUSED, candidates=MAPPED_CANDIDATES), ATTRS)

    def test_a_weak_label_takes_the_model_score_but_is_not_agreement(self, mapped):
        cell = _cell(mapped, "m1", "industry")
        assert (cell.support, cell.n_sources) == (0, 1)
        assert (cell.confidence, cell.confidence_source) == (0.1132, CONFIDENCE_MODEL)

    def test_the_candidate_keeps_the_source_s_own_label(self, mapped):
        (cand,) = _cell(mapped, "m1", "industry").candidates
        assert cand.value == "Telecommunication"
        assert cand.compared == "Diversified Telecommunication Services"

    def test_confidence_is_the_highest_score_among_the_candidates_that_agree(self, mapped):
        cell = _cell(mapped, "m4", "industry")  # both labels map to the fused name; scores 0.4 and 0.2
        assert (cell.support, cell.n_sources, cell.confidence) == (0, 2, 0.4)
        cell = _cell(mapped, "m2", "industry")  # fused Banks; dbpedia's Diversified Financials does not agree
        assert (cell.support, cell.n_sources, cell.confidence) == (1, 2, 0.9)

    def test_a_row_without_a_fusion_value_is_compared_as_it_is(self, mapped):
        cell = _cell(mapped, "m3", "industry")
        assert (cell.support, cell.n_sources, cell.confidence) == (1, 1, 0.8)
        assert cell.candidates[0].compared == "Software"

    def test_an_agreement_scored_run_keeps_its_support_and_confidence(self, tmp_path):
        """No `score` column: a weak label is not agreement, so mapping it must not raise the confidence."""
        run = load_run(write_run(tmp_path, fused=WEAK_FUSED, candidates=WEAK_CANDIDATES), ATTRS)
        both = _cell(run, "w1", "industry")  # forbes agrees; dbpedia's weak label does not
        assert (both.support, both.n_sources, both.confidence) == (1, 2, 0.5)
        weak_only = _cell(run, "w2", "industry")
        assert (weak_only.support, weak_only.n_sources, weak_only.confidence) == (0, 1, 0.3333)
        assert both.confidence_source == weak_only.confidence_source == CONFIDENCE_AGREEMENT
        # the column changes nothing for these cells: without it they read the same
        plain = (
            "\n".join(",".join(line.split(",")[:-1]) for line in WEAK_CANDIDATES.strip().split("\n")) + "\n"
        )
        without = load_run(write_run(tmp_path / "x", fused=WEAK_FUSED, candidates=plain), ATTRS)
        for cluster in ("w1", "w2"):
            a, b = _cell(run, cluster, "industry"), _cell(without, cluster, "industry")
            assert (a.support, a.n_sources, a.confidence) == (b.support, b.n_sources, b.confidence)

    def test_without_the_column_a_mapped_label_still_does_not_agree(self, tmp_path):
        # A run from before the column: the label is all the API sees, so nothing agrees with the fused value
        without = CANDIDATES.replace("c1,founded", "c1,industry,r9,dbpedia,Telecommunication\nc1,founded", 1)
        fused = FUSED.replace(",Software,", ",Diversified Telecommunication Services,")
        cell = _cell(load_run(write_run(tmp_path, fused=fused, candidates=without), ATTRS), "c1", "industry")
        assert (cell.support, cell.confidence_source) == (0, CONFIDENCE_AGREEMENT)

    @pytest.mark.parametrize("fill", ["copy", "empty"])
    def test_a_fusion_value_that_adds_nothing_changes_nothing(self, tmp_path, fill):
        """An all-equal or all-empty column behaves like no column: same cells, options and evidence."""
        lines = CANDIDATES.strip().split("\n")
        extra = ["fusion_value"] + [line.split(",")[4] if fill == "copy" else "" for line in lines[1:]]
        with_column = "\n".join(f"{line},{col}" for line, col in zip(lines, extra, strict=True)) + "\n"
        base = load_run(write_run(tmp_path / "a", candidates=CANDIDATES), ATTRS)
        other = load_run(write_run(tmp_path / "b", candidates=with_column), ATTRS)

        def view(run):
            return [
                (c.cell_id, c.fused_value, c.support, c.n_sources, c.confidence, c.confidence_source)
                for c in run.cells.values()
            ] + [(options_for(c), evidence_for(c, options_for(c))) for c in run.cells.values()]

        assert view(other) == view(base)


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
