"""Endpoint tests against the tiny run defined in conftest (expected counts derived there)."""

import csv
import io
import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import FUSION_RUN, cell_id, edit_decisions

STATUS_OF_ENGINE_DECISION = {"accept": "auto_accepted", "review": "needs_review", "unresolved": "unresolved"}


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
            {"name": "dbpedia", "n_records": 2},
            {"name": "forbes", "n_records": 2},
            {"name": "fullcontact", "n_records": 1},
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
            json={"cell_id": cid, "action": "accept", "value": "600000000", "reviewer": "lily"},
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
        body = {"cell_id": cid, "action": "edit", "value": "550000000", "reviewer": "lily", "note": "10-K"}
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
            "reviewer": "lily",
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


class TestFusionRuns:
    """Runs written by the fusion container (fixture described in conftest)."""

    def test_list_shows_each_runs_own_default_threshold(self, fusion_client):
        runs = {r["run_id"]: r for r in fusion_client.get("/api/runs").json()}
        assert (runs[FUSION_RUN]["threshold"], runs[FUSION_RUN]["engine_tolerance"]) == (1.0, 0.01)
        assert runs[FUSION_RUN]["method"] == "Fusion engine: tuned rules"
        assert (runs["tiny"]["threshold"], runs["tiny"]["engine_tolerance"]) == (0.75, None)

    def test_default_labels_are_the_engine_decisions(self, fusion_client, fusion_run):
        # An engine threshold of 0.6 also accepts c_vw name (0.6667), which the server default
        # of 0.75 would send to review.
        def at_0_6(d: dict) -> dict:
            vw_name = (d["cluster_id"], d["attribute"]) == ("c_vw", "name")
            return {**d, "threshold": 0.6, "decision": "accept" if vw_name else d["decision"]}

        edit_decisions(fusion_run, at_0_6)
        lines = (fusion_run / "fusion_decisions.jsonl").read_text().splitlines()
        engine = {(d["cluster_id"], d["attribute"]): d["decision"] for d in map(json.loads, lines)}
        page = fusion_client.get(f"/api/runs/{FUSION_RUN}/cells", params={"status": "all"}).json()
        assert page["total"] == 16
        labels = {(c["cluster_id"], c["attribute"]): c["auto_status"] for c in page["items"]}
        assert labels == {key: STATUS_OF_ENGINE_DECISION[d] for key, d in engine.items()}
        body = fusion_client.get(f"/api/runs/{FUSION_RUN}").json()
        assert body["threshold"] == 0.6
        counts = body["counts"]
        assert (counts["auto_accepted"], counts["needs_review"], counts["unresolved"]) == (13, 3, 0)

    def test_a_chosen_threshold_overrides_the_engine(self, fusion_client):
        # at 0.5 only c_acme name (0.3333) stays below
        body = fusion_client.get(f"/api/runs/{FUSION_RUN}", params={"threshold": 0.5}).json()
        assert body["threshold"] == 0.5
        assert (body["counts"]["auto_accepted"], body["counts"]["needs_review"]) == (15, 1)

    def test_no_engine_threshold_accepts_nothing(self, fusion_client, fusion_run):
        edit_decisions(fusion_run, lambda d: {**d, "threshold": None, "decision": "review"})
        body = fusion_client.get(f"/api/runs/{FUSION_RUN}").json()
        assert (body["threshold"], body["engine_tolerance"]) == (None, 0.01)
        assert (body["counts"]["auto_accepted"], body["counts"]["needs_review"]) == (0, 16)
        assert fusion_client.get(f"/api/runs/{FUSION_RUN}/cells").json()["total"] == 16
        rows = csv.DictReader(io.StringIO(fusion_client.get(f"/api/runs/{FUSION_RUN}/export.csv").text))
        assert {r["country_status"] for r in rows} == {"needs_review"}

    def test_evidence_counts_the_engines_supporting_sources(self, fusion_client):
        cid = cell_id(fusion_client, FUSION_RUN, "Acme", "name")
        cell = fusion_client.get(f"/api/runs/{FUSION_RUN}/cells/{cid}").json()
        assert (cell["confidence"], cell["support"], cell["n_sources"]) == (0.3333, 1, 3)
        assert cell["evidence"].startswith("1 of 3 sources agree with the selected value.")

    def test_review_records_the_engine_decision(self, fusion_client, settings):
        for attribute in ("name", "country"):  # engine: review, accept
            cid = cell_id(fusion_client, FUSION_RUN, "Acme", attribute)
            fusion_client.post(f"/api/runs/{FUSION_RUN}/decisions", json={"cell_id": cid, "action": "accept"})
        lines = (settings.reviews_dir / f"{FUSION_RUN}.jsonl").read_text().splitlines()
        reviews = [json.loads(line) for line in lines]
        assert [(r["cluster_id"], r["fusion_decision"], r["final_value"]) for r in reviews] == [
            ("c_acme", "review", "Acme"),
            ("c_acme", "accept", "United States"),
        ]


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
