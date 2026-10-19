"""Endpoint tests for key people that fusion combines from several sources' lists."""

import csv
import io

from conftest import cell_id, write_run

# Smiths Group in the MaDI-Bench validation gold: DBpedia's and FullContact's founders together.
FUSED = '_id,name,keypeople\nc9,Smiths Group,"[""Samuel Smith (watchmaker)"", ""Candace Bradshaw""]"\n'
CANDIDATES = (
    "cluster_id,attribute,record_id,source,value\n"
    'c9,keypeople,d9,dbpedia,"[""Samuel Smith (watchmaker)""]"\n'
    'c9,keypeople,f9,fullcontact,"[""Candace Bradshaw""]"\n'
)


def _export_row(client):
    [row] = csv.DictReader(io.StringIO(client.get("/api/runs/people/export.csv").text))
    return row


def test_combined_list_credits_both_sources_but_stays_in_review(client, runs_dir):
    write_run(runs_dir, "people", fused=FUSED, candidates=CANDIDATES)
    cid = cell_id(client, "people", "Smiths", "keypeople")
    detail = client.get(f"/api/runs/people/cells/{cid}").json()
    # Confidence keeps exact matching: (0 + 1) / (2 + 2), as before.
    assert (detail["confidence"], detail["auto_status"]) == (0.25, "needs_review")
    assert detail["final_sources"] == ["dbpedia", "fullcontact"]
    fused_option = detail["options"][0]
    assert (fused_option["sources"], fused_option["support"]) == (["dbpedia", "fullcontact"], 0)
    assert _export_row(client)["keypeople_sources"] == "d9|f9"


def test_an_edit_that_adds_a_name_stays_the_reviewers(client, runs_dir):
    write_run(runs_dir, "people", fused=FUSED, candidates=CANDIDATES)
    cid = cell_id(client, "people", "Smiths", "keypeople")
    edited = '["Samuel Smith (watchmaker)", "Candace Bradshaw", "Andrew Reynolds Smith"]'
    client.post("/api/runs/people/decisions", json={"cell_id": cid, "action": "edit", "value": edited})
    assert client.get(f"/api/runs/people/cells/{cid}").json()["final_sources"] == []
    assert _export_row(client)["keypeople_sources"] == "reviewer"
