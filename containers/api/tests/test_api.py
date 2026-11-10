"""Endpoint tests against the tiny run defined in conftest (expected counts derived there)."""

import csv
import io
import json
import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import cell_id
from trustmerge_api.config import load_settings
from trustmerge_api.main import create_app


class TestMeta:
    def test_health(self, client):
        assert client.get("/api/health").json() == {"status": "ok", "version": "0.1.0", "runs": 1}

    def test_schema_lists_target_attributes_without_id(self, client):
        attrs = client.get("/api/schema").json()
        assert [a["name"] for a in attrs] == [
            "name",
            "founded",
            "country",
            "city",
            "industry",
            "assets",
            "revenue",
            "keypeople",
        ]
        assert {a["name"] for a in attrs if a["required"]} == {
            "name",
            "founded",
            "country",
            "city",
            "industry",
            "assets",
            "revenue",
        }


class TestRuns:
    def test_list(self, client):
        [run] = client.get("/api/runs").json()
        assert run["run_id"] == "tiny"
        assert run["method"] == "Tiny test run"
        assert (run["n_entities"], run["n_cells"]) == (2, 16)
        assert run["threshold"] == 0.75  # server default

    def test_summary_counts_default_threshold(self, client):
        body = client.get("/api/runs/tiny").json()
        assert body["threshold"] == 0.75
        assert body["counts"] == {
            "total": 16,
            "auto_accepted": 3,
            "needs_review": 8,
            "unresolved": 5,
            "reviewed": 0,
            "pending_review": 8,
        }
        per = {a["attribute"]: a for a in body["per_attribute"]}
        assert (per["country"]["auto_accepted"], per["country"]["needs_review"]) == (1, 1)
        assert per["keypeople"]["unresolved"] == 2
        assert body["sources"] == [
            {"name": "dbpedia", "n_records": 2, "columns": None},
            {"name": "forbes", "n_records": 2, "columns": None},
            {"name": "fullcontact", "n_records": 1, "columns": None},
        ]

    def test_summary_types_scores(self, client):
        scores = client.get("/api/runs/tiny").json()["scores"]
        assert scores["validation"]["overall_accuracy_all_gold"] == 0.5
        assert scores["validation"]["per_attribute_accuracy_all_gold"] == {}

    def test_summary_lower_threshold_accepts_more(self, client):
        # at 0.5: c1 has 7 cells >= 0.5, c2 has name, country, industry -> 10; c2 founded (0.0) stays
        counts = client.get("/api/runs/tiny", params={"threshold": 0.5}).json()["counts"]
        assert (counts["auto_accepted"], counts["needs_review"], counts["unresolved"]) == (10, 1, 5)

    def test_one_broken_run_does_not_hide_the_others(self, client, runs_dir):
        broken = runs_dir / "broken"
        broken.mkdir()
        (broken / "fused.csv").write_text("_id,name\nb1,B\n")
        (broken / "run.json").write_text('{"method": "trunc')
        assert [r["run_id"] for r in client.get("/api/runs").json()] == ["tiny"]
        assert client.get("/api/runs/broken").status_code == 422

    def test_malformed_score_fields_are_dropped(self, client, runs_dir):
        (runs_dir / "tiny" / "scores.json").write_text('{"test": {"overall_accuracy_all_gold": "high"}}')
        assert client.get("/api/runs/tiny").json()["scores"] is None

    def test_unknown_run_and_bad_threshold(self, client):
        assert client.get("/api/runs/nope").status_code == 404
        assert client.get("/api/runs/tiny", params={"threshold": 1.5}).status_code == 422


class TestAddedSource:
    """A run made by the upload pipeline says which source it added; the API passes that on for the app."""

    @staticmethod
    def write_meta(runs_dir, **meta):
        (runs_dir / "tiny" / "run.json").write_text(json.dumps({"method": "Tiny test run", **meta}))

    def test_the_run_list_and_summary_name_the_added_source_and_its_columns(self, client, runs_dir):
        columns = [{"name": "ref", "attribute": "id"}, {"name": "company_name", "attribute": "name"}]
        self.write_meta(
            runs_dir, added_source="fullcontact", started_from="app", added_source_columns=columns
        )
        (info,) = client.get("/api/runs").json()
        assert (info["added_source"], info["started_from"]) == ("fullcontact", "app")
        sources = {s["name"]: s for s in client.get("/api/runs/tiny").json()["sources"]}
        assert sources["fullcontact"]["columns"] == columns
        assert sources["forbes"]["columns"] is None

    def test_a_run_without_them_has_none(self, client):
        (info,) = client.get("/api/runs").json()
        assert (info["added_source"], info["started_from"]) == (None, None)
        assert all(s["columns"] is None for s in client.get("/api/runs/tiny").json()["sources"])

    def test_malformed_values_are_dropped_and_the_run_stays_valid(self, client, runs_dir):
        self.write_meta(runs_dir, added_source=5, started_from="somewhere", added_source_columns="ref")
        (info,) = client.get("/api/runs").json()
        assert (info["added_source"], info["started_from"]) == (None, None)
        self.write_meta(runs_dir, added_source="fullcontact", added_source_columns=[{"name": 1}, "x"])
        sources = {s["name"]: s for s in client.get("/api/runs/tiny").json()["sources"]}
        assert sources["fullcontact"]["columns"] == []


class TestRunThreshold:
    """run.json's `threshold` is the run's default; a threshold in the request still wins."""

    @staticmethod
    def set_threshold(runs_dir, value):
        (runs_dir / "tiny" / "run.json").write_text(
            json.dumps({"method": "Tiny test run", "threshold": value})
        )

    def test_is_the_default_for_the_list_summary_and_queue(self, client, runs_dir):
        self.set_threshold(runs_dir, 0.5)
        assert client.get("/api/runs").json()[0]["threshold"] == 0.5
        body = client.get("/api/runs/tiny").json()
        assert body["threshold"] == 0.5
        # the same counts as asking for 0.5 explicitly (TestRuns.test_summary_lower_threshold_accepts_more)
        counts = body["counts"]
        assert (counts["auto_accepted"], counts["needs_review"], counts["unresolved"]) == (10, 1, 5)
        assert client.get("/api/runs/tiny/cells").json()["total"] == 1

    def test_a_request_threshold_wins(self, client, runs_dir):
        self.set_threshold(runs_dir, 0.5)
        body = client.get("/api/runs/tiny", params={"threshold": 0.75}).json()
        assert body["threshold"] == 0.75
        assert body["counts"]["auto_accepted"] == 3
        # The run's own default stays visible next to the applied threshold, for the app's reset button.
        assert body["default_threshold"] == 0.5
        assert client.get("/api/runs").json()[0]["default_threshold"] == 0.5

    def test_without_the_key_the_server_default_applies(self, client):
        # The fixture's run.json has no threshold, like runs written before fusion recorded one.
        assert client.get("/api/runs/tiny").json()["threshold"] == 0.75

    def test_null_accepts_nothing_like_fusion_s_own_decisions(self, client, runs_dir):
        self.set_threshold(runs_dir, None)  # no threshold met the run's tolerance
        body = client.get("/api/runs/tiny").json()
        assert body["threshold"] == 1.0
        assert body["counts"]["auto_accepted"] == 0

    def test_records_cell_detail_and_export_use_it(self, client, runs_dir):
        # Acme's country (confidence 0.8) is auto-accepted at the server default, 0.75.
        cid = cell_id(client, "tiny", "Acme", "country")
        assert client.get(f"/api/runs/tiny/cells/{cid}").json()["auto_status"] == "auto_accepted"
        self.set_threshold(runs_dir, None)
        assert client.get(f"/api/runs/tiny/cells/{cid}").json()["auto_status"] == "needs_review"
        records = client.get("/api/runs/tiny/records").json()["items"]
        assert all(c["status"] != "auto_accepted" for r in records for c in r["cells"].values())
        export = client.get("/api/runs/tiny/export.csv").text
        assert "auto_accepted" not in export and "needs_review" in export

    def test_a_decision_records_the_run_s_own_label(self, client, runs_dir):
        self.set_threshold(runs_dir, 1.0)  # the run auto-accepts nothing
        page = client.get(
            "/api/runs/tiny/cells", params={"status": "auto_accepted", "threshold": 0.75}
        ).json()
        cid = page["items"][0]["cell_id"]  # accepted at the server default, not at the run's 1.0
        r = client.post(
            "/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept", "reviewer": "t"}
        )
        assert r.status_code == 201
        assert r.json()["fusion_decision"] == "review"

    @pytest.mark.parametrize("bad", ['"high"', "1.5", "-0.1", "true", "[0.9]", "NaN", "Infinity"])
    def test_an_invalid_threshold_makes_the_run_invalid(self, client, runs_dir, bad):
        (runs_dir / "tiny" / "run.json").write_text('{"method": "Tiny test run", "threshold": ' + bad + "}")
        assert client.get("/api/runs").json() == []
        r = client.get("/api/runs/tiny")
        assert r.status_code == 422
        assert "threshold" in r.json()["detail"]


class TestQueue:
    def test_default_queue_is_needs_review_least_confident_first(self, client):
        page = client.get("/api/runs/tiny/cells").json()
        assert page["total"] == 8
        confs = [i["confidence"] for i in page["items"]]
        assert confs == sorted(confs)
        first = page["items"][0]
        assert (first["entity_name"], first["attribute"], first["confidence"]) == (
            "Globex",
            "founded",
            0.0,
        )
        assert first["evidence"] == "1 source provides a value, but the fusion step selected none."

    def test_filters_and_paging(self, client):
        assert client.get("/api/runs/tiny/cells", params={"attribute": "revenue"}).json()["total"] == 1
        assert client.get("/api/runs/tiny/cells", params={"q": "glob"}).json()["total"] == 4
        assert client.get("/api/runs/tiny/cells", params={"status": "unresolved"}).json()["total"] == 5
        page = client.get("/api/runs/tiny/cells", params={"status": "all", "limit": 5, "offset": 15}).json()
        assert (page["total"], len(page["items"])) == (16, 1)

    def test_cell_item_carries_options_and_candidates(self, client):
        cid = cell_id(client, "tiny", "Acme", "revenue")
        item = client.get(f"/api/runs/tiny/cells/{cid}").json()
        assert item["fused_value"] == "500000000"
        assert [(o["value"], o["is_selected"]) for o in item["options"]] == [
            ("500000000", True),
            ("600000000", False),
        ]
        assert {c["record_id"] for c in item["candidates"]} == {"r1", "r2"}
        assert item["final_sources"] == ["forbes"]
        assert item["history"] == []

    def test_unknown_cell(self, client):
        assert client.get("/api/runs/tiny/cells/nope.name").status_code == 404

    def test_final_sources_identify_unnamed_candidates(self, client: TestClient, runs_dir: Path) -> None:
        candidates = runs_dir / "tiny" / "candidates.csv"
        candidates.write_text(
            candidates.read_text().replace("c1,city,r2,dbpedia,Boston", "c1,city,r2,,Boston")
        )
        cid = cell_id(client, "tiny", "Acme", "city")
        detail = client.get(f"/api/runs/tiny/cells/{cid}").json()
        assert detail["candidates"][0]["source"] == ""
        assert detail["n_sources"] == 1
        assert detail["final_sources"] == ["r2"]


class TestDecisions:
    def test_accept_other_option_then_edit_latest_wins(self, client):
        cid = cell_id(client, "tiny", "Acme", "revenue")
        r1 = client.post(
            "/api/runs/tiny/decisions",
            json={"cell_id": cid, "action": "accept", "value": "600000000", "reviewer": "andrew"},
        )
        assert r1.status_code == 201
        assert r1.json()["previous_value"] == "500000000"
        assert r1.json()["fusion_decision"] == "review"  # 0.5 is below the 0.75 default
        client.post(
            "/api/runs/tiny/decisions",
            json={"cell_id": cid, "action": "edit", "value": "550000000"},
        )

        item = client.get(f"/api/runs/tiny/cells/{cid}").json()
        assert (item["final_status"], item["final_value"]) == ("reviewer_edited", "550000000")
        assert item["final_sources"] == []
        assert [h["action"] for h in item["history"]] == ["accept", "edit"]

        counts = client.get("/api/runs/tiny").json()["counts"]
        assert (counts["reviewed"], counts["pending_review"]) == (1, 7)
        assert client.get("/api/runs/tiny/cells", params={"reviewed": False}).json()["total"] == 7

    def test_accept_without_value_keeps_fused_and_unresolved_clears_value(self, client):
        cid = cell_id(client, "tiny", "Acme", "city")
        assert (
            client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept"}).json()["value"]
            == "Boston"
        )
        body = client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "unresolved"}).json()
        assert body["value"] is None
        assert client.get(f"/api/runs/tiny/cells/{cid}").json()["final_sources"] == []
        assert len(client.get("/api/runs/tiny/decisions").json()) == 2
        lines = client.get("/api/runs/tiny/decisions.jsonl").text.strip().splitlines()
        assert len(lines) == 2

    def test_review_log_follows_the_shared_review_format(self, client, settings):
        # docs/shared_formats/review.schema.json: these fields and no others
        cid = cell_id(client, "tiny", "Acme", "revenue")
        body = {"cell_id": cid, "action": "edit", "value": "550000000", "reviewer": "andrew", "note": "10-K"}
        client.post("/api/runs/tiny/decisions", json=body)
        [line] = (settings.reviews_dir / "tiny.jsonl").read_text().splitlines()
        review = json.loads(line)
        timestamp = review.pop("timestamp")
        assert review == {
            "schema_version": 1,
            "run_id": "tiny",
            "cluster_id": "c1",
            "attribute": "revenue",
            "action": "edit",
            "final_value": "550000000",
            "fusion_chosen_value": "500000000",
            "fusion_decision": "review",
            "reviewer": "andrew",
            "comment": "10-K",
            "seconds_spent": None,
        }
        assert datetime.fromisoformat(timestamp).tzinfo is not None

    def test_review_log_records_what_the_reviewer_saw(self, client, settings):
        accepted = cell_id(client, "tiny", "Acme", "name")  # 0.75: auto-accepted at the default
        empty = cell_id(client, "tiny", "Globex", "founded")  # nothing fused
        none = cell_id(client, "tiny", "Acme", "keypeople")  # no source has a value
        client.post("/api/runs/tiny/decisions", json={"cell_id": accepted, "action": "unresolved"})
        client.post("/api/runs/tiny/decisions", json={"cell_id": empty, "action": "edit", "value": "1950"})
        client.post("/api/runs/tiny/decisions", json={"cell_id": none, "action": "edit", "value": "Ada"})
        lines = (settings.reviews_dir / "tiny.jsonl").read_text().splitlines()
        reviews = [json.loads(line) for line in lines]
        assert [(r["fusion_decision"], r["fusion_chosen_value"], r["final_value"]) for r in reviews] == [
            ("accept", "Acme", None),
            ("review", None, "1950"),
            ("unresolved", None, "Ada"),
        ]

    def test_a_broken_review_line_is_skipped_and_not_extended(self, client, settings):
        # Another writer (MS5 simulated reviewers) could leave a truncated last line.
        cid = cell_id(client, "tiny", "Acme", "city")
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept"})
        log = settings.reviews_dir / "tiny.jsonl"
        log.write_text(log.read_text() + '{"schema_version": 1, "run_id": "ti')
        assert client.get("/api/runs/tiny").status_code == 200
        posted = client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "unresolved"}).json()
        lines = log.read_text().splitlines()
        assert len(lines) == 3 and json.loads(lines[2])["action"] == "unresolved"
        history = client.get(f"/api/runs/tiny/cells/{cid}").json()["history"]
        assert [(h["decision_id"], h["action"]) for h in history] == [("1", "accept"), ("3", "unresolved")]
        assert posted["decision_id"] == "3"

    @pytest.mark.parametrize(
        "change",
        [
            {"action": "reject"},  # an action the API does not know
            {"fusion_decision": "maybe"},
            {"final_value": 1950},  # not a string
            {"cluster_id": 5},
        ],
    )
    def test_a_review_outside_the_format_is_skipped(self, client, settings, change):
        # Another writer (MS5 simulated reviewers, a later schema version) can add lines the API
        # cannot use; the run must still load, and the line stays in the raw log.
        cid = cell_id(client, "tiny", "Acme", "city")
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept"})
        log = settings.reviews_dir / "tiny.jsonl"
        [line] = log.read_text().splitlines()
        log.write_text(log.read_text() + json.dumps({**json.loads(line), **change}) + "\n")
        for path in ("/api/runs/tiny", "/api/runs/tiny/records", "/api/runs/tiny/export.csv"):
            assert client.get(path).status_code == 200, path
        assert [d["decision_id"] for d in client.get("/api/runs/tiny/decisions").json()] == ["1"]
        assert len(client.get(f"/api/runs/tiny/cells/{cid}").json()["history"]) == 1
        assert len(client.get("/api/runs/tiny/decisions.jsonl").text.splitlines()) == 2

    def test_unicode_line_separators_stay_inside_one_review(self, client):
        # JSON leaves U+2028, U+2029 and U+0085 unescaped; str.splitlines() would break on them.
        cid = cell_id(client, "tiny", "Acme", "city")
        note = "from the PDF:\u2028page 2\u2029end\x85"
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept", "note": note})
        posted = client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "unresolved"}).json()
        history = client.get(f"/api/runs/tiny/cells/{cid}").json()["history"]
        assert [(h["decision_id"], h["note"]) for h in history] == [("1", note), ("2", None)]
        assert posted["decision_id"] == "2"

    def test_reviews_read_back_with_cell_and_line_ids(self, client):
        cid = cell_id(client, "tiny", "Acme", "city")
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept"})
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit", "value": "Cambridge"})
        history = client.get(f"/api/runs/tiny/cells/{cid}").json()["history"]
        assert [(h["cell_id"], h["action"], h["value"]) for h in history] == [
            (cid, "accept", "Boston"),
            (cid, "edit", "Cambridge"),
        ]
        assert len({h["decision_id"] for h in history}) == 2
        download = client.get("/api/runs/tiny/decisions.jsonl")
        assert 'filename="tiny_reviews.jsonl"' in download.headers["content-disposition"]
        assert [json.loads(line)["final_value"] for line in download.text.splitlines()] == [
            "Boston",
            "Cambridge",
        ]

    def test_accept_rejects_empty_and_invented_values(self, client):
        # Globex founded: fused value empty, one source says 1950
        cid = cell_id(client, "tiny", "Globex", "founded")
        post = lambda body: client.post("/api/runs/tiny/decisions", json={"cell_id": cid, **body})  # noqa: E731
        assert post({"action": "accept"}).status_code == 422
        assert post({"action": "accept", "value": "1999"}).status_code == 422
        assert post({"action": "accept", "value": "1950-01-01"}).json()["value"] == "1950-01-01"
        assert post({"action": "edit", "value": "1999"}).status_code == 201

    def test_stale_decision_is_ignored_after_fused_value_changes(self, client, runs_dir):
        cid = cell_id(client, "tiny", "Acme", "revenue")
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit", "value": "7"})
        fused = runs_dir / "tiny" / "fused.csv"
        fused.write_text(fused.read_text().replace("500000000", "600000000"))
        stat = fused.stat()
        os.utime(fused, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        item = client.get(f"/api/runs/tiny/cells/{cid}").json()
        assert (item["final_status"], item["final_value"], item["decision"]) == (
            "needs_review",
            "600000000",
            None,
        )
        assert len(item["history"]) == 1  # still visible in the audit trail
        assert item["final_sources"] == ["dbpedia"]
        assert client.get("/api/runs/tiny").json()["counts"]["reviewed"] == 0

    @pytest.mark.parametrize(
        ("attribute", "value", "sources", "records"),
        [
            ("founded", "1925-12-31", ["fullcontact"], "r3"),
            ("name", "acmé", ["dbpedia", "forbes"], "r1|r2"),
            ("country", "States, United", ["dbpedia", "forbes", "fullcontact"], "r1|r2|r3"),
            ("revenue", "606,000,000", ["dbpedia"], "r2"),
            ("assets", "1,014,000,000", ["dbpedia", "forbes"], "r1|r2"),
            # The original assets option groups both sources, but this edit only
            # agrees with Forbes. Numeric tolerance is not transitive.
            ("assets", "985000000", ["forbes"], "r1"),
        ],
    )
    def test_final_sources_use_the_same_agreement_as_export(
        self, client: TestClient, attribute: str, value: str, sources: list[str], records: str
    ) -> None:
        cid = cell_id(client, "tiny", "Acme", attribute)
        response = client.post(
            "/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit", "value": value}
        )
        assert response.status_code == 201
        detail = client.get(f"/api/runs/tiny/cells/{cid}").json()
        assert detail["final_value"] == value
        assert detail["final_sources"] == sources
        exported = {
            row["cluster_id"]: row
            for row in csv.DictReader(io.StringIO(client.get("/api/runs/tiny/export.csv").text))
        }
        assert exported["c1"][f"{attribute}_sources"] == records

    def test_validation(self, client):
        cid = cell_id(client, "tiny", "Acme", "city")
        assert (
            client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit"}).status_code
            == 422
        )
        assert (
            client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "drop"}).status_code
            == 422
        )
        assert (
            client.post(
                "/api/runs/tiny/decisions", json={"cell_id": "x.name", "action": "accept"}
            ).status_code
            == 404
        )


class TestReviewLogLimit:
    """TM_REVIEW_LOG_MAX_BYTES bounds a run's review log on the public deployment."""

    def test_a_full_log_refuses_the_next_decision_and_keeps_what_it_has(self, settings):
        unlimited = TestClient(create_app(settings))
        body = {"cell_id": cell_id(unlimited, "tiny", "Acme", "name"), "action": "accept", "reviewer": "t"}
        assert unlimited.post("/api/runs/tiny/decisions", json=body).status_code == 201
        log = settings.reviews_dir / "tiny.jsonl"
        one_line = log.stat().st_size

        client = TestClient(create_app(replace(settings, review_log_max_bytes=2 * one_line)))
        assert client.post("/api/runs/tiny/decisions", json=body).status_code == 201  # exactly at the limit
        r = client.post("/api/runs/tiny/decisions", json=body)
        assert r.status_code == 507
        assert "full" in r.json()["detail"]
        assert log.stat().st_size == 2 * one_line
        assert len(client.get("/api/runs/tiny/decisions").json()) == 2

    @pytest.mark.parametrize(("raw", "expected"), [(None, None), ("", None), ("1000000", 1_000_000)])
    def test_setting(self, monkeypatch, raw, expected):
        if raw is None:
            monkeypatch.delenv("TM_REVIEW_LOG_MAX_BYTES", raising=False)
        else:
            monkeypatch.setenv("TM_REVIEW_LOG_MAX_BYTES", raw)
        assert load_settings().review_log_max_bytes == expected

    @pytest.mark.parametrize("raw", ["0", "-5", "1e6", "lots"])
    def test_setting_rejects_anything_but_a_positive_byte_count(self, monkeypatch, raw):
        monkeypatch.setenv("TM_REVIEW_LOG_MAX_BYTES", raw)
        with pytest.raises(ValueError, match="TM_REVIEW_LOG_MAX_BYTES"):
            load_settings()


class TestRecordsAndExport:
    def test_records(self, client):
        page = client.get("/api/runs/tiny/records", params={"q": "acme"}).json()
        assert page["total"] == 1
        rec = page["items"][0]
        assert rec["sources"] == ["dbpedia", "forbes", "fullcontact"]
        assert rec["cells"]["country"] == {
            "cell_id": rec["cells"]["country"]["cell_id"],
            "value": "United States",
            "status": "auto_accepted",
            "confidence": 0.8,
        }
        assert rec["cells"]["keypeople"]["status"] == "unresolved"

    def test_export_csv_reflects_decisions_and_provenance(self, client):
        cid = cell_id(client, "tiny", "Acme", "revenue")
        client.post("/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit", "value": "1"})
        assert client.head("/api/runs/tiny/export.csv").status_code == 200
        resp = client.get("/api/runs/tiny/export.csv")
        assert resp.headers["content-type"].startswith("text/csv")
        rows = {r["cluster_id"]: r for r in csv.DictReader(io.StringIO(resp.text))}
        acme = rows["c1"]
        assert acme["member_records"] == "r1|r2|r3"
        assert (acme["revenue"], acme["revenue_status"], acme["revenue_sources"]) == (
            "1",
            "reviewer_edited",
            "reviewer",
        )
        assert (acme["country_status"], acme["country_confidence"], acme["country_sources"]) == (
            "auto_accepted",
            "0.8000",
            "r1|r2|r3",
        )
        assert acme["founded_sources"] == "r2"  # only the 1921 source agrees with the fused 1921
        assert (rows["c2"]["city"], rows["c2"]["city_status"]) == ("", "unresolved")

    def test_export_confidence_belongs_to_the_exported_value(self, client):
        cid = cell_id(client, "tiny", "Acme", "revenue")
        client.post(
            "/api/runs/tiny/decisions", json={"cell_id": cid, "action": "accept", "value": "600000000"}
        )
        rows = {
            r["cluster_id"]: r
            for r in csv.DictReader(io.StringIO(client.get("/api/runs/tiny/export.csv").text))
        }
        acme = rows["c1"]
        assert (acme["revenue"], acme["revenue_confidence"], acme["revenue_sources"]) == (
            "600000000",
            "",
            "r2",
        )
        rec = client.get("/api/runs/tiny/records", params={"q": "acme"}).json()["items"][0]
        assert rec["cells"]["revenue"]["confidence"] is None

    def test_export_escapes_formulas(self, client):
        cid = cell_id(client, "tiny", "Acme", "city")
        client.post(
            "/api/runs/tiny/decisions", json={"cell_id": cid, "action": "edit", "value": "=HYPERLINK(1)"}
        )
        rows = {
            r["cluster_id"]: r
            for r in csv.DictReader(io.StringIO(client.get("/api/runs/tiny/export.csv").text))
        }
        assert rows["c1"]["city"] == "'=HYPERLINK(1)"


class TestSourcePreview:
    def test_maps_columns_to_target_schema(self, client):
        data = "Company,Country,Sales,Assets,Industry,Founded,Ticker\nAcme,US,5,9,Software,1921,ACM\n,,,,,,\n"
        body = client.post("/api/sources/preview", files={"file": ("forbes.csv", data, "text/csv")}).json()
        mapping = {c["name"]: c["suggested_attribute"] for c in body["columns"]}
        assert mapping == {
            "Company": "name",
            "Country": "country",
            "Sales": "revenue",
            "Assets": "assets",
            "Industry": "industry",
            "Founded": "founded",
            "Ticker": None,
        }
        assert body["unmapped_required"] == ["city"]
        assert (body["n_rows"], body["n_columns"]) == (2, 7)
        company = next(c for c in body["columns"] if c["name"] == "Company")
        assert (company["non_empty"], company["sample_values"]) == (1, ["Acme"])

    def test_extra_fields_do_not_shift_columns(self, client):
        body = client.post(
            "/api/sources/preview", files={"file": ("x.csv", "a,b\n1,2,3,4\n", "text/csv")}
        ).json()
        assert [c["sample_values"] for c in body["columns"]] == [["1"], ["2"]]

    def test_rejects_unparseable_file(self, client):
        resp = client.post("/api/sources/preview", files={"file": ("x.csv", b"", "text/csv")})
        assert resp.status_code == 422


def test_openapi_file_matches_the_api(client):
    """The frontend generates its types from containers/frontend/openapi.json; keep it in sync."""
    import json
    from pathlib import Path

    spec_path = Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"
    assert json.loads(spec_path.read_text()) == client.app.openapi(), (
        "openapi.json is stale: regenerate it (see containers/frontend/README.md)"
    )
